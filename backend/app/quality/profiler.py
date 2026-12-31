from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.connectors.base import BaseDataConnector
from app.connectors.registry import build_connector
from app.core.config import Settings
from app.models.platform import (
    ColumnEnumProfile,
    DataSource,
    QualityCheckRun,
    QualityRule,
    TableMeta,
    TableTrustState,
)
from app.quality.privacy import is_enum_profile_candidate


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _quote_ident(ident: str) -> str:
    escaped = ident.replace('"', '""')
    return f'"{escaped}"'


def _parse_datetime(val: Any) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.replace(tzinfo=None)
    return datetime.fromisoformat(str(val))


class QualityProfilerService:
    """Push-down data quality & low-cardinality enum profiling engine.

    Enforces cloud cost discipline:
    - Merges all table quality rules + candidate enum cardinalities into ONE single-scan SQL.
    - Applies an explicit time-window partition filter whenever a time column exists.
    - Merges Top-N enum value profiling into ONE batched UNION ALL query per table.
    - Never samples PII or high-cardinality identifier columns.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _build_time_filter(self, table: TableMeta, reference_time: datetime) -> str:
        if not table.time_column:
            return ""
        cutoff = (reference_time - timedelta(days=self.settings.quality_lookback_days)).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        return f"WHERE {_quote_ident(table.time_column)} >= TIMESTAMP '{cutoff}'"

    def _build_merged_quality_sql(
        self,
        table: TableMeta,
        rules: list[QualityRule],
        enum_candidates: list[str],
        where_clause: str,
    ) -> str:
        fq_table = f"{_quote_ident(table.schema_name)}.{_quote_ident(table.table_name)}"
        select_exprs: list[str] = ["COUNT(*) AS __row_count"]

        if table.time_column:
            select_exprs.append(f"MAX({_quote_ident(table.time_column)}) AS __latest_ts")

        seen_aliases: set[str] = {"__row_count", "__latest_ts"}

        for rule in rules:
            col = rule.column_name
            if rule.rule_type == "pk_unique" and col:
                alias = f"__distinct_{col}"
                if alias not in seen_aliases:
                    select_exprs.append(f"COUNT(DISTINCT {_quote_ident(col)}) AS {alias}")
                    seen_aliases.add(alias)
                null_alias = f"__nulls_{col}"
                if null_alias not in seen_aliases:
                    qcol = _quote_ident(col)
                    select_exprs.append(
                        f"SUM(CASE WHEN {qcol} IS NULL THEN 1 ELSE 0 END) AS {null_alias}"
                    )
                    seen_aliases.add(null_alias)
            elif rule.rule_type == "null_rate" and col:
                alias = f"__nulls_{col}"
                if alias not in seen_aliases:
                    select_exprs.append(
                        f"SUM(CASE WHEN {_quote_ident(col)} IS NULL THEN 1 ELSE 0 END) AS {alias}"
                    )
                    seen_aliases.add(alias)
            elif rule.rule_type == "non_negative" and col:
                alias = f"__neg_{col}"
                if alias not in seen_aliases:
                    select_exprs.append(
                        f"SUM(CASE WHEN {_quote_ident(col)} < 0 THEN 1 ELSE 0 END) AS {alias}"
                    )
                    seen_aliases.add(alias)

        for col_name in enum_candidates:
            alias = f"__card_{col_name}"
            if alias not in seen_aliases:
                select_exprs.append(f"COUNT(DISTINCT {_quote_ident(col_name)}) AS {alias}")
                seen_aliases.add(alias)

        projections = ", ".join(select_exprs)
        sql = f"SELECT {projections} FROM {fq_table}"
        if where_clause:
            sql = f"{sql} {where_clause}"
        return sql

    def _build_batched_enum_sql(
        self,
        table: TableMeta,
        qualified_columns: list[str],
        where_clause: str,
    ) -> str:
        fq_table = f"{_quote_ident(table.schema_name)}.{_quote_ident(table.table_name)}"
        top_n = self.settings.quality_enum_top_n
        subqueries: list[str] = []

        for col in qualified_columns:
            qcol = _quote_ident(col)
            col_literal = col.replace("'", "''")
            cond = (
                f"{where_clause} AND {qcol} IS NOT NULL"
                if where_clause
                else f"WHERE {qcol} IS NOT NULL"
            )
            subqueries.append(
                f"SELECT '{col_literal}' AS column_name, "
                f"CAST({qcol} AS VARCHAR) AS enum_value, "
                f"COUNT(*) AS value_count "
                f"FROM {fq_table} {cond} "
                f"GROUP BY {qcol} "
                f"ORDER BY value_count DESC "
                f"LIMIT {top_n}"
            )

        wrapped = [f"SELECT * FROM ({sq}) AS __e_{idx}" for idx, sq in enumerate(subqueries)]
        return " UNION ALL ".join(wrapped)

    def _evaluate_rule(
        self,
        rule: QualityRule,
        stats: dict[str, Any],
        reference_time: datetime,
    ) -> tuple[bool, float | None, str]:
        row_count = int(stats.get("__row_count") or 0)
        col = rule.column_name
        params = rule.params_json or {}

        if rule.rule_type == "row_count_min":
            min_rows = int(params.get("min_rows", 1))
            passed = row_count >= min_rows
            msg = (
                f"Row count {row_count} meets minimum threshold ({min_rows})."
                if passed
                else f"Row count {row_count} is below minimum threshold ({min_rows})."
            )
            return passed, float(row_count), msg

        if rule.rule_type == "freshness_sla":
            max_hours = float(
                params.get("max_staleness_hours", self.settings.quality_default_freshness_sla_hours)
            )
            latest_ts = _parse_datetime(stats.get("__latest_ts"))
            if latest_ts is None:
                return (
                    False,
                    None,
                    f"No timestamp values found in '{col}' within lookback window.",
                )
            age_hours = round(max((reference_time - latest_ts).total_seconds() / 3600.0, 0.0), 2)
            passed = age_hours <= max_hours
            msg = (
                f"Data freshness is {age_hours}h (within {max_hours}h SLA)."
                if passed
                else (
                    f"Data is stale by {age_hours}h, exceeding {max_hours}h SLA "
                    f"(latest: {latest_ts.isoformat()})."
                )
            )
            return passed, age_hours, msg

        if rule.rule_type == "pk_unique" and col:
            distinct_cnt = int(stats.get(f"__distinct_{col}") or 0)
            null_cnt = int(stats.get(f"__nulls_{col}") or 0)
            dup_count = max(row_count - null_cnt - distinct_cnt, 0)
            passed = dup_count == 0 and null_cnt == 0
            msg = (
                f"Primary key '{col}' is unique with 0 duplicates and 0 nulls."
                if passed
                else (
                    f"Primary key '{col}' violation: "
                    f"{dup_count} duplicate rows and {null_cnt} nulls detected."
                )
            )
            return passed, float(dup_count), msg

        if rule.rule_type == "null_rate" and col:
            max_rate = float(params.get("max_null_rate", 0.05))
            null_cnt = int(stats.get(f"__nulls_{col}") or 0)
            rate = round(null_cnt / row_count, 4) if row_count > 0 else 0.0
            passed = rate <= max_rate
            msg = (
                f"Column '{col}' null rate is {rate:.2%} (within {max_rate:.2%} limit)."
                if passed
                else (
                    f"Column '{col}' null rate is {rate:.2%}, "
                    f"exceeding {max_rate:.2%} limit ({null_cnt} nulls)."
                )
            )
            return passed, rate, msg

        if rule.rule_type == "non_negative" and col:
            neg_cnt = int(stats.get(f"__neg_{col}") or 0)
            passed = neg_cnt == 0
            msg = (
                f"Column '{col}' has 0 negative values."
                if passed
                else f"Column '{col}' contains {neg_cnt} negative values."
            )
            return passed, float(neg_cnt), msg

        return True, None, f"Skipped unsupported rule type '{rule.rule_type}'."

    async def run_for_table(
        self,
        session: AsyncSession,
        table: TableMeta,
        connector: BaseDataConnector,
        reference_time: datetime | None = None,
    ) -> dict[str, Any]:
        now = reference_time or _utcnow()
        enabled_rules = [r for r in table.quality_rules if r.is_enabled]
        enum_candidates = [
            c.column_name
            for c in table.columns
            if not c.is_sensitive and is_enum_profile_candidate(c.column_name, c.data_type)
        ]

        where_clause = self._build_time_filter(table, now)
        merged_sql = self._build_merged_quality_sql(
            table, enabled_rules, enum_candidates, where_clause
        )
        executed_sqls: list[str] = [merged_sql]

        res = await connector.execute_query(
            merged_sql, limit=1, timeout_seconds=self.settings.query_default_timeout_seconds
        )
        stats = res.rows[0] if res.rows else {}

        # Refresh table latest_data_at / row_count if observed
        if "__latest_ts" in stats and stats["__latest_ts"] is not None:
            table.latest_data_at = _parse_datetime(stats["__latest_ts"])
        if "__row_count" in stats and stats["__row_count"] is not None:
            table.row_count = int(stats["__row_count"])

        # Evaluate quality rules & record check runs
        blocking_reasons: list[dict[str, Any]] = []
        warning_reasons: list[dict[str, Any]] = []
        rule_results: list[dict[str, Any]] = []

        for rule in enabled_rules:
            passed, metric_val, message = self._evaluate_rule(rule, stats, now)
            run_record = QualityCheckRun(
                table_id=table.id,
                rule_name=rule.rule_name,
                rule_type=rule.rule_type,
                severity=rule.severity,
                passed=passed,
                metric_value=metric_val,
                message=message,
                executed_sql=merged_sql,
                checked_at=now,
            )
            session.add(run_record)

            item = {
                "rule_name": rule.rule_name,
                "rule_type": rule.rule_type,
                "column_name": rule.column_name,
                "severity": rule.severity,
                "passed": passed,
                "metric_value": metric_val,
                "message": message,
            }
            rule_results.append(item)
            if not passed:
                if rule.severity == "blocked":
                    blocking_reasons.append(item)
                else:
                    warning_reasons.append(item)

        # Low-cardinality enum profiling (batched into 1 SQL query)
        qualified_enum_cols: list[tuple[str, int]] = []
        for col_name in enum_candidates:
            card = int(stats.get(f"__card_{col_name}") or 0)
            if 1 <= card <= self.settings.quality_enum_max_cardinality:
                qualified_enum_cols.append((col_name, card))

        profiled_enums: list[str] = []
        existing_profiles = {p.column_name: p for p in table.enum_profiles}

        if qualified_enum_cols:
            enum_sql = self._build_batched_enum_sql(
                table, [c[0] for c in qualified_enum_cols], where_clause
            )
            executed_sqls.append(enum_sql)
            enum_res = await connector.execute_query(
                enum_sql,
                limit=min(
                    len(qualified_enum_cols) * self.settings.quality_enum_top_n,
                    self.settings.query_max_limit,
                ),
                timeout_seconds=self.settings.query_default_timeout_seconds,
            )
            grouped: dict[str, list[dict[str, Any]]] = {c[0]: [] for c in qualified_enum_cols}
            total_rows = max(int(stats.get("__row_count") or 0), 1)
            for row in enum_res.rows:
                cname = str(row["column_name"])
                if cname in grouped:
                    cnt = int(row["value_count"])
                    grouped[cname].append(
                        {
                            "value": row["enum_value"],
                            "count": cnt,
                            "ratio": round(cnt / total_rows, 4),
                        }
                    )

            for col_name, card in qualified_enum_cols:
                prof = existing_profiles.get(col_name)
                if prof is None:
                    prof = ColumnEnumProfile(
                        table_id=table.id,
                        column_name=col_name,
                        distinct_count=card,
                        top_values_json=grouped[col_name],
                        profiled_at=now,
                    )
                    session.add(prof)
                else:
                    prof.distinct_count = card
                    prof.top_values_json = grouped[col_name]
                    prof.profiled_at = now
                profiled_enums.append(col_name)

        # Aggregate Trust Gate status (blocked > warning > healthy)
        if blocking_reasons:
            trust_status = "blocked"
            summary = f"BLOCKED: {len(blocking_reasons)} critical rule(s) failed."
        elif warning_reasons:
            trust_status = "warning"
            summary = f"WARNING: {len(warning_reasons)} non-blocking rule(s) triggered."
        else:
            trust_status = "healthy"
            summary = f"HEALTHY: all {len(enabled_rules)} quality rule(s) passed."

        trust = table.trust_state
        if trust is None:
            trust = TableTrustState(
                table_id=table.id,
                status=trust_status,
                summary=summary,
                blocking_reasons_json=blocking_reasons,
                warning_reasons_json=warning_reasons,
                executed_sql_count=len(executed_sqls),
                last_checked_at=now,
            )
            session.add(trust)
        else:
            trust.status = trust_status
            trust.summary = summary
            trust.blocking_reasons_json = blocking_reasons
            trust.warning_reasons_json = warning_reasons
            trust.executed_sql_count = len(executed_sqls)
            trust.last_checked_at = now

        return {
            "table_name": table.table_name,
            "trust_status": trust_status,
            "summary": summary,
            "rules_evaluated": len(rule_results),
            "blocking_reasons": blocking_reasons,
            "warning_reasons": warning_reasons,
            "profiled_enum_columns": profiled_enums,
            "executed_sqls": executed_sqls,
            "checked_at": now.isoformat(),
        }

    async def run_for_datasource(
        self,
        session: AsyncSession,
        datasource: DataSource,
        *,
        table_name: str | None = None,
        connector: BaseDataConnector | None = None,
        reference_time: datetime | None = None,
    ) -> dict[str, Any]:
        conn = connector or build_connector(
            datasource.connector_type,
            datasource.config_json,
            max_limit=self.settings.query_max_limit,
        )
        stmt = (
            select(TableMeta)
            .where(TableMeta.data_source_id == datasource.id)
            .options(
                selectinload(TableMeta.columns),
                selectinload(TableMeta.quality_rules),
                selectinload(TableMeta.enum_profiles),
                selectinload(TableMeta.trust_state),
            )
            .order_by(TableMeta.table_name)
        )
        if table_name:
            stmt = stmt.where(TableMeta.table_name == table_name)

        tables = (await session.execute(stmt)).scalars().all()
        reports = []
        for tbl in tables:
            report = await self.run_for_table(
                session, tbl, conn, reference_time=reference_time
            )
            reports.append(report)

        await session.commit()
        return {
            "data_source": datasource.name,
            "tables_checked": len(reports),
            "results": reports,
        }
