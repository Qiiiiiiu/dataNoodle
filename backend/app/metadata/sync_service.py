from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.connectors.base import BaseDataConnector
from app.connectors.registry import build_connector
from app.core.config import Settings
from app.models.platform import ColumnMeta, DataSource, QualityRule, TableMeta
from app.quality.privacy import is_sensitive_column

MONETARY_KEYWORDS = ("amount", "price", "revenue", "cost", "gmv")


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


async def ensure_default_datasource(session: AsyncSession, settings: Settings) -> DataSource:
    """Idempotently register the local DuckDB mock Lakehouse as the default data source."""
    stmt = select(DataSource).where(DataSource.name == "demo_lakehouse")
    result = await session.execute(stmt)
    ds = result.scalar_one_or_none()
    duckdb_path = str(settings.resolved_duckdb_path())

    if ds is None:
        ds = DataSource(
            name="demo_lakehouse",
            connector_type="duckdb_mock",
            dialect="duckdb",
            config_json={"db_path": duckdb_path},
            is_active=True,
        )
        session.add(ds)
        await session.commit()
        await session.refresh(ds)
    elif ds.config_json.get("db_path") != duckdb_path:
        ds.config_json = {**ds.config_json, "db_path": duckdb_path}
        ds.updated_at = _utcnow()
        await session.commit()
        await session.refresh(ds)

    return ds


def _build_default_rules_for_table(
    table: TableMeta,
    columns: list[ColumnMeta],
    default_sla_hours: int,
) -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = [
        {
            "rule_name": "row_count_positive",
            "rule_type": "row_count_min",
            "column_name": None,
            "severity": "blocked",
            "params_json": {"min_rows": 1},
        }
    ]
    if table.time_column:
        rules.append(
            {
                "rule_name": f"freshness_{table.time_column}",
                "rule_type": "freshness_sla",
                "column_name": table.time_column,
                "severity": "warning",
                "params_json": {"max_staleness_hours": default_sla_hours},
            }
        )
    if table.primary_key_column:
        rules.append(
            {
                "rule_name": f"pk_unique_{table.primary_key_column}",
                "rule_type": "pk_unique",
                "column_name": table.primary_key_column,
                "severity": "blocked",
                "params_json": {},
            }
        )
    for col in columns:
        lower = col.column_name.lower()
        upper_type = col.data_type.upper()
        if any(kw in lower for kw in MONETARY_KEYWORDS) and any(
            num in upper_type for num in ("DOUBLE", "FLOAT", "DECIMAL", "INT", "BIGINT")
        ):
            rules.append(
                {
                    "rule_name": f"null_rate_{col.column_name}",
                    "rule_type": "null_rate",
                    "column_name": col.column_name,
                    "severity": "warning",
                    "params_json": {"max_null_rate": 0.05},
                }
            )
            rules.append(
                {
                    "rule_name": f"non_negative_{col.column_name}",
                    "rule_type": "non_negative",
                    "column_name": col.column_name,
                    "severity": "blocked",
                    "params_json": {},
                }
            )
    return rules


class MetadataSyncService:
    """Synchronizes L1 physical metadata read-only from upstream data sources."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def sync_datasource(
        self,
        session: AsyncSession,
        datasource: DataSource,
        connector: BaseDataConnector | None = None,
    ) -> dict[str, Any]:
        conn = connector or build_connector(
            datasource.connector_type,
            datasource.config_json,
            max_limit=self.settings.query_max_limit,
        )
        physical_tables = await conn.list_tables()
        now = _utcnow()

        synced_tables = 0
        synced_columns = 0
        created_rules = 0

        existing_stmt = (
            select(TableMeta)
            .where(TableMeta.data_source_id == datasource.id)
            .options(
                selectinload(TableMeta.columns),
                selectinload(TableMeta.quality_rules),
            )
        )
        existing_rows = (await session.execute(existing_stmt)).scalars().all()
        existing_by_key = {(t.schema_name, t.table_name): t for t in existing_rows}

        for ptable in physical_tables:
            key = (ptable.schema_name, ptable.table_name)
            tmeta = existing_by_key.get(key)
            if tmeta is None:
                tmeta = TableMeta(
                    data_source_id=datasource.id,
                    schema_name=ptable.schema_name,
                    table_name=ptable.table_name,
                    table_type=ptable.table_type,
                    row_count=ptable.row_count,
                    time_column=ptable.time_column,
                    primary_key_column=ptable.primary_key_column,
                    latest_data_at=ptable.latest_data_at,
                    last_synced_at=now,
                )
                session.add(tmeta)
                await session.flush()
                existing_cols: dict[str, ColumnMeta] = {}
                existing_rule_names: set[str] = set()
            else:
                tmeta.table_type = ptable.table_type
                tmeta.row_count = ptable.row_count
                tmeta.time_column = ptable.time_column
                tmeta.primary_key_column = ptable.primary_key_column
                tmeta.latest_data_at = ptable.latest_data_at
                tmeta.last_synced_at = now
                existing_cols = {c.column_name: c for c in tmeta.columns}
                existing_rule_names = {r.rule_name for r in tmeta.quality_rules}

            physical_cols = await conn.get_table_columns(ptable.schema_name, ptable.table_name)
            seen_col_names: set[str] = set()
            current_col_models: list[ColumnMeta] = []

            for pcol in physical_cols:
                seen_col_names.add(pcol.column_name)
                sensitive = is_sensitive_column(pcol.column_name)
                cmeta = existing_cols.get(pcol.column_name)
                if cmeta is None:
                    cmeta = ColumnMeta(
                        table_id=tmeta.id,
                        column_name=pcol.column_name,
                        data_type=pcol.data_type,
                        is_nullable=pcol.is_nullable,
                        ordinal_position=pcol.ordinal_position,
                        is_sensitive=sensitive,
                    )
                    session.add(cmeta)
                else:
                    cmeta.data_type = pcol.data_type
                    cmeta.is_nullable = pcol.is_nullable
                    cmeta.ordinal_position = pcol.ordinal_position
                    cmeta.is_sensitive = sensitive
                current_col_models.append(cmeta)
                synced_columns += 1

            # Drop columns removed upstream
            for old_name, old_col in existing_cols.items():
                if old_name not in seen_col_names:
                    await session.delete(old_col)

            # Seed default L3 quality rules idempotently
            default_rules = _build_default_rules_for_table(
                tmeta,
                current_col_models,
                default_sla_hours=self.settings.quality_default_freshness_sla_hours,
            )
            for rule_def in default_rules:
                if rule_def["rule_name"] not in existing_rule_names:
                    session.add(QualityRule(table_id=tmeta.id, **rule_def))
                    created_rules += 1

            synced_tables += 1

        await session.commit()
        return {
            "data_source": datasource.name,
            "synced_tables": synced_tables,
            "synced_columns": synced_columns,
            "created_default_rules": created_rules,
            "synced_at": now.isoformat(),
        }
