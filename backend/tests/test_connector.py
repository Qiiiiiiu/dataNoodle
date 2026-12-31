from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.seed_demo_lakehouse import seed_lakehouse  # noqa: E402

from app.connectors.base import QueryJobStatus  # noqa: E402
from app.connectors.duckdb_mock import DuckDBMockConnector  # noqa: E402
from app.connectors.sql_guard import SQLGuardError, parse_and_validate_readonly, transpile_sql  # noqa: E402


@pytest.fixture
def demo_duckdb(tmp_path: Path) -> Path:
    db_file = tmp_path / "test_lakehouse.duckdb"
    seed_lakehouse(db_file, scenario="healthy", days=10, orders_per_day=50)
    return db_file


async def test_connector_discovery_and_health(demo_duckdb: Path) -> None:
    connector = DuckDBMockConnector(demo_duckdb)
    health = await connector.health_check()
    assert health["connected"] is True
    assert health["read_only"] is True
    assert health["dialect"] == "duckdb"

    tables = await connector.list_tables()
    names = {t.table_name for t in tables}
    assert names == {"dim_products", "dim_regions", "dim_users", "dwd_orders"}

    orders = next(t for t in tables if t.table_name == "dwd_orders")
    assert orders.row_count == 500
    assert orders.primary_key_column == "order_id"
    assert orders.time_column == "created_at"


async def test_connector_async_pagination_and_explain(demo_duckdb: Path) -> None:
    connector = DuckDBMockConnector(demo_duckdb, max_limit=200)

    # EXPLAIN dry-run valid & invalid
    ok_plan = await connector.explain_sql("SELECT order_id, pay_amount FROM dwd_orders")
    assert ok_plan.valid is True
    assert ok_plan.plan_text

    bad_plan = await connector.explain_sql("SELECT nonexistent_col FROM dwd_orders")
    assert bad_plan.valid is False
    assert bad_plan.error is not None

    # Async submit / poll / fetch with pagination
    job1 = await connector.submit_query(
        "SELECT order_id, pay_amount FROM dwd_orders ORDER BY order_id",
        limit=10,
        offset=0,
    )
    assert job1.status == QueryJobStatus.SUCCEEDED
    status = await connector.get_query_status(job1.job_id)
    assert status.status == QueryJobStatus.SUCCEEDED

    page1 = await connector.fetch_query_results(job1.job_id)
    page2 = await connector.execute_query(
        "SELECT order_id, pay_amount FROM dwd_orders ORDER BY order_id",
        limit=10,
        offset=10,
    )
    assert page1.row_count == 10
    assert page2.row_count == 10
    assert {r["order_id"] for r in page1.rows}.isdisjoint({r["order_id"] for r in page2.rows})


async def test_connector_concurrent_readonly_queries(demo_duckdb: Path) -> None:
    connector = DuckDBMockConnector(demo_duckdb)

    async def _run(i: int) -> int:
        res = await connector.execute_query(
            f"SELECT COUNT(*) AS cnt, {i} AS tag FROM dwd_orders", limit=1
        )
        return int(res.rows[0]["cnt"])

    counts = await asyncio.gather(*[_run(i) for i in range(10)])
    assert counts == [500] * 10


@pytest.mark.parametrize(
    "bad_sql",
    [
        "DROP TABLE dwd_orders",
        "DELETE FROM dwd_orders WHERE 1=1",
        "INSERT INTO dim_regions VALUES (99, 'X', 'X', 'X', NOW())",
        "UPDATE dwd_orders SET pay_amount = 0",
        "SELECT 1; DROP TABLE dwd_orders",
    ],
)
def test_sql_guard_blocks_non_readonly(bad_sql: str) -> None:
    with pytest.raises(SQLGuardError):
        parse_and_validate_readonly(bad_sql, dialect="duckdb")


def test_sql_transpile_multi_dialect() -> None:
    base_sql = (
        "SELECT COUNT(*) AS cnt, "
        "SUM(CASE WHEN pay_amount IS NULL THEN 1 ELSE 0 END) AS nulls "
        "FROM dwd_orders "
        "WHERE created_at >= TIMESTAMP '2026-12-01 00:00:00'"
    )
    doris_sql = transpile_sql(base_sql, source_dialect="duckdb", target_dialect="doris")
    trino_sql = transpile_sql(base_sql, source_dialect="duckdb", target_dialect="trino")
    assert "SELECT" in doris_sql.upper()
    assert "SELECT" in trino_sql.upper()
