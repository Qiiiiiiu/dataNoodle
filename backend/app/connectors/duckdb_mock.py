from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

from app.connectors.base import (
    BaseDataConnector,
    ExplainResult,
    PhysicalColumnInfo,
    PhysicalTableInfo,
    QueryJob,
    QueryJobStatus,
    QueryResult,
)
from app.connectors.sql_guard import (
    SQLGuardError,
    apply_pagination_and_transpile,
    parse_and_validate_readonly,
)

TIME_COLUMN_CANDIDATES = ("created_at", "updated_at", "event_time", "order_date", "dt")


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _quote_ident(ident: str) -> str:
    escaped = ident.replace('"', '""')
    return f'"{escaped}"'


def _infer_primary_key(table_name: str, column_names: list[str]) -> str | None:
    lower_map = {c.lower(): c for c in column_names}
    stem = table_name.lower()
    for prefix in ("dwd_", "dim_", "fct_", "ods_", "ads_"):
        if stem.startswith(prefix):
            stem = stem[len(prefix) :]
            break
    singular = stem[:-1] if stem.endswith("s") else stem
    for candidate in (f"{singular}_id", "id", f"{stem}_id"):
        if candidate in lower_map:
            return lower_map[candidate]
    for c in column_names:
        if c.lower().endswith("_id"):
            return c
    return None


def _infer_time_column(columns: list[PhysicalColumnInfo]) -> str | None:
    lower_map = {c.column_name.lower(): c for c in columns}
    for candidate in TIME_COLUMN_CANDIDATES:
        if candidate in lower_map:
            return lower_map[candidate].column_name
    for c in columns:
        dt = c.data_type.upper()
        if "TIMESTAMP" in dt or dt == "DATE":
            return c.column_name
    return None


class DuckDBMockConnector(BaseDataConnector):
    """Read-only local DuckDB adapter mocking a cloud Lakehouse SQL engine.

    All synchronous DuckDB calls execute inside ``asyncio.to_thread`` with ``read_only=True``
    to prevent event-loop blocking and allow concurrent readers without file-lock conflicts.
    """

    connector_type = "duckdb_mock"
    dialect = "duckdb"

    def __init__(self, db_path: str | Path, max_limit: int = 1000) -> None:
        self.db_path = Path(db_path)
        self.max_limit = max_limit
        self._jobs: dict[str, QueryJob] = {}
        self._results: dict[str, QueryResult] = {}
        self._active_connections: dict[str, duckdb.DuckDBPyConnection] = {}

    def _connect_readonly(self) -> duckdb.DuckDBPyConnection:
        if not self.db_path.exists():
            raise FileNotFoundError(
                f"Demo DuckDB file not found at '{self.db_path}'. "
                "Run scripts/seed_demo_lakehouse.py first."
            )
        return duckdb.connect(str(self.db_path), read_only=True)

    async def health_check(self) -> dict[str, Any]:
        def _ping() -> dict[str, Any]:
            if not self.db_path.exists():
                return {
                    "connector_type": self.connector_type,
                    "dialect": self.dialect,
                    "read_only": True,
                    "connected": False,
                    "db_path": str(self.db_path),
                    "error": "DuckDB file not found",
                }
            con = self._connect_readonly()
            try:
                version = con.execute("SELECT version()").fetchone()[0]
                return {
                    "connector_type": self.connector_type,
                    "dialect": self.dialect,
                    "read_only": True,
                    "connected": True,
                    "engine_version": version,
                    "db_path": str(self.db_path),
                }
            finally:
                con.close()

        return await asyncio.to_thread(_ping)

    async def list_tables(self) -> list[PhysicalTableInfo]:
        def _discover() -> list[PhysicalTableInfo]:
            con = self._connect_readonly()
            try:
                rows = con.execute(
                    """
                    SELECT table_schema, table_name, table_type
                    FROM information_schema.tables
                    WHERE table_schema NOT IN ('information_schema', 'pg_catalog')
                    ORDER BY table_schema, table_name
                    """
                ).fetchall()

                tables: list[PhysicalTableInfo] = []
                for schema_name, table_name, table_type in rows:
                    col_rows = con.execute(
                        """
                        SELECT column_name, data_type, is_nullable, ordinal_position
                        FROM information_schema.columns
                        WHERE table_schema = ? AND table_name = ?
                        ORDER BY ordinal_position
                        """,
                        [schema_name, table_name],
                    ).fetchall()
                    cols = [
                        PhysicalColumnInfo(
                            column_name=r[0],
                            data_type=r[1],
                            is_nullable=(str(r[2]).upper() == "YES"),
                            ordinal_position=int(r[3]),
                        )
                        for r in col_rows
                    ]
                    fq_table = f"{_quote_ident(schema_name)}.{_quote_ident(table_name)}"
                    time_col = _infer_time_column(cols)
                    pk_col = _infer_primary_key(table_name, [c.column_name for c in cols])

                    if time_col:
                        stat_sql = (
                            f"SELECT COUNT(*), MAX({_quote_ident(time_col)}) FROM {fq_table}"
                        )
                        row_count, latest_val = con.execute(stat_sql).fetchone()
                    else:
                        row_count = con.execute(f"SELECT COUNT(*) FROM {fq_table}").fetchone()[0]
                        latest_val = None

                    latest_dt: datetime | None = None
                    if isinstance(latest_val, datetime):
                        latest_dt = latest_val.replace(tzinfo=None)
                    elif latest_val is not None:
                        latest_dt = datetime.fromisoformat(str(latest_val))

                    tables.append(
                        PhysicalTableInfo(
                            schema_name=schema_name,
                            table_name=table_name,
                            table_type=table_type,
                            row_count=int(row_count),
                            time_column=time_col,
                            primary_key_column=pk_col,
                            latest_data_at=latest_dt,
                        )
                    )
                return tables
            finally:
                con.close()

        return await asyncio.to_thread(_discover)

    async def get_table_columns(
        self, schema_name: str, table_name: str
    ) -> list[PhysicalColumnInfo]:
        def _cols() -> list[PhysicalColumnInfo]:
            con = self._connect_readonly()
            try:
                rows = con.execute(
                    """
                    SELECT column_name, data_type, is_nullable, ordinal_position
                    FROM information_schema.columns
                    WHERE table_schema = ? AND table_name = ?
                    ORDER BY ordinal_position
                    """,
                    [schema_name, table_name],
                ).fetchall()
                return [
                    PhysicalColumnInfo(
                        column_name=r[0],
                        data_type=r[1],
                        is_nullable=(str(r[2]).upper() == "YES"),
                        ordinal_position=int(r[3]),
                    )
                    for r in rows
                ]
            finally:
                con.close()

        return await asyncio.to_thread(_cols)

    async def explain_sql(self, sql: str) -> ExplainResult:
        try:
            validated_sql = parse_and_validate_readonly(sql, dialect=self.dialect).sql(
                dialect=self.dialect
            )
        except SQLGuardError as exc:
            return ExplainResult(valid=False, dialect=self.dialect, error=str(exc))

        def _explain() -> ExplainResult:
            con = self._connect_readonly()
            try:
                plan_rows = con.execute(f"EXPLAIN {validated_sql}").fetchall()
                plan_text = "\n".join(str(r[-1]) for r in plan_rows)
                return ExplainResult(valid=True, dialect=self.dialect, plan_text=plan_text)
            except Exception as exc:  # noqa: BLE001
                return ExplainResult(valid=False, dialect=self.dialect, error=str(exc))
            finally:
                con.close()

        return await asyncio.to_thread(_explain)

    async def submit_query(
        self,
        sql: str,
        *,
        limit: int = 100,
        offset: int = 0,
        timeout_seconds: float = 30.0,
    ) -> QueryJob:
        job_id = str(uuid.uuid4())
        created = _utcnow()

        try:
            bounded_sql = apply_pagination_and_transpile(
                sql,
                dialect=self.dialect,
                limit=limit,
                offset=offset,
                max_limit=self.max_limit,
            )
        except SQLGuardError as exc:
            failed_job = QueryJob(
                job_id=job_id,
                status=QueryJobStatus.FAILED,
                sql=sql,
                dialect=self.dialect,
                created_at=created,
                completed_at=_utcnow(),
                error=str(exc),
            )
            self._jobs[job_id] = failed_job
            return failed_job

        job = QueryJob(
            job_id=job_id,
            status=QueryJobStatus.RUNNING,
            sql=bounded_sql,
            dialect=self.dialect,
            created_at=created,
        )
        self._jobs[job_id] = job

        start = time.perf_counter()

        def _run_query() -> tuple[list[str], list[dict[str, Any]]]:
            con = self._connect_readonly()
            self._active_connections[job_id] = con
            try:
                cursor = con.execute(bounded_sql)
                columns = [desc[0] for desc in (cursor.description or [])]
                raw_rows = cursor.fetchall()
                records = [dict(zip(columns, row, strict=False)) for row in raw_rows]
                return columns, records
            finally:
                self._active_connections.pop(job_id, None)
                con.close()

        try:
            columns, records = await asyncio.wait_for(
                asyncio.to_thread(_run_query), timeout=timeout_seconds
            )
            elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
            self._results[job_id] = QueryResult(
                job_id=job_id,
                sql=bounded_sql,
                dialect=self.dialect,
                columns=columns,
                rows=records,
                row_count=len(records),
                elapsed_ms=elapsed_ms,
                truncated=len(records) >= min(limit, self.max_limit),
            )
            job.status = QueryJobStatus.SUCCEEDED
            job.completed_at = _utcnow()
        except TimeoutError:
            await self.cancel_query(job_id)
            job.status = QueryJobStatus.CANCELLED
            job.completed_at = _utcnow()
            job.error = f"Query exceeded timeout of {timeout_seconds}s"
        except Exception as exc:  # noqa: BLE001
            job.status = QueryJobStatus.FAILED
            job.completed_at = _utcnow()
            job.error = str(exc)

        return job

    async def get_query_status(self, job_id: str) -> QueryJob:
        if job_id not in self._jobs:
            raise KeyError(f"Unknown query job_id: {job_id}")
        return self._jobs[job_id]

    async def fetch_query_results(self, job_id: str) -> QueryResult:
        if job_id not in self._results:
            job = self._jobs.get(job_id)
            if job and job.error:
                raise RuntimeError(job.error)
            raise KeyError(f"No results available for job_id: {job_id}")
        return self._results[job_id]

    async def cancel_query(self, job_id: str) -> bool:
        con = self._active_connections.get(job_id)
        if con is not None:
            with contextlib.suppress(Exception):
                con.interrupt()
            return True
        return False
