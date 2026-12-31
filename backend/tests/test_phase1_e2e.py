from __future__ import annotations

import sys
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.seed_demo_lakehouse import seed_lakehouse  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture
async def test_env(tmp_path: Path):
    duckdb_path = tmp_path / "demo_lakehouse.duckdb"
    sqlite_path = tmp_path / "noodle_app.db"
    seed_lakehouse(duckdb_path, scenario="healthy", days=15, orders_per_day=80)

    settings = Settings(
        app_db_url=f"sqlite+aiosqlite:///{sqlite_path.as_posix()}",
        demo_duckdb_path=str(duckdb_path),
        quality_default_freshness_sla_hours=24,
        quality_lookback_days=30,
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, duckdb_path


async def test_health_wal_and_readonly(test_env) -> None:
    client, _ = test_env
    resp = await client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["app_db"]["dialect"] == "sqlite"
    assert body["app_db"]["journal_mode"].lower() == "wal"
    assert body["upstream_connector"]["connected"] is True
    assert body["upstream_connector"]["read_only"] is True


async def test_metadata_sync_idempotency_and_privacy_flags(test_env) -> None:
    client, _ = test_env

    # Sync twice to verify strict idempotency
    r1 = await client.post("/api/v1/metadata/sync")
    assert r1.status_code == 200
    assert r1.json()["synced_tables"] == 4
    assert r1.json()["created_default_rules"] > 0

    r2 = await client.post("/api/v1/metadata/sync")
    assert r2.status_code == 200
    assert r2.json()["synced_tables"] == 4
    assert r2.json()["created_default_rules"] == 0

    tables_resp = await client.get("/api/v1/metadata/tables")
    assert tables_resp.status_code == 200
    tables = tables_resp.json()
    assert len(tables) == 4

    users_tbl = next(t for t in tables if t["table_name"] == "dim_users")
    cols_by_name = {c["column_name"]: c for c in users_tbl["columns"]}
    assert cols_by_name["customer_phone"]["is_sensitive"] is True
    assert cols_by_name["customer_email"]["is_sensitive"] is True
    assert cols_by_name["user_segment"]["is_sensitive"] is False


async def test_quality_profiling_cost_discipline_and_enum_privacy(test_env) -> None:
    client, _ = test_env
    await client.post("/api/v1/metadata/sync")

    q_resp = await client.post("/api/v1/quality/run")
    assert q_resp.status_code == 200
    q_body = q_resp.json()
    assert q_body["tables_checked"] == 4

    # Verify cloud-cost discipline on dwd_orders: <= 2 batched SQL queries + time partition filter
    orders_report = next(r for r in q_body["results"] if r["table_name"] == "dwd_orders")
    assert len(orders_report["executed_sqls"]) <= 2
    assert "WHERE" in orders_report["executed_sqls"][0].upper()
    assert "TIMESTAMP" in orders_report["executed_sqls"][0].upper()

    # Verify low-cardinality enums captured & PII/ID columns strictly excluded
    orders_detail = (await client.get("/api/v1/metadata/tables/dwd_orders")).json()
    order_enum_cols = {p["column_name"]: p for p in orders_detail["enum_profiles"]}
    assert "channel" in order_enum_cols
    assert "order_status" in order_enum_cols
    assert "order_id" not in order_enum_cols
    assert "user_id" not in order_enum_cols

    users_detail = (await client.get("/api/v1/metadata/tables/dim_users")).json()
    user_enum_cols = {p["column_name"] for p in users_detail["enum_profiles"]}
    assert "user_segment" in user_enum_cols
    assert "customer_phone" not in user_enum_cols
    assert "customer_email" not in user_enum_cols
    assert "user_id" not in user_enum_cols


async def test_trust_gate_four_state_lifecycle(test_env) -> None:
    client, duckdb_path = test_env
    await client.post("/api/v1/metadata/sync")

    # 1. Healthy -> GREEN
    await client.post("/api/v1/quality/run", json={"table_name": "dwd_orders"})
    g1 = (await client.get("/api/v1/quality/trust-gate/dwd_orders")).json()
    assert g1["status"] == "healthy"
    assert g1["ai_allowed"] is True
    assert g1["requires_warning"] is False
    assert g1["blocking_reasons"] == []
    assert g1["warning_reasons"] == []

    # 2. Stale (48h behind) -> YELLOW WARNING
    seed_lakehouse(duckdb_path, scenario="stale", days=15, orders_per_day=80)
    await client.post("/api/v1/quality/run", json={"table_name": "dwd_orders"})
    g2 = (await client.get("/api/v1/quality/trust-gate/dwd_orders")).json()
    assert g2["status"] == "warning"
    assert g2["ai_allowed"] is True
    assert g2["requires_warning"] is True
    assert any(r["rule_type"] == "freshness_sla" for r in g2["warning_reasons"])

    # 3. Duplicate PK (25 duplicates) -> RED BLOCKED
    seed_lakehouse(duckdb_path, scenario="duplicate_pk", days=15, orders_per_day=80)
    await client.post("/api/v1/quality/run", json={"table_name": "dwd_orders"})
    g3 = (await client.get("/api/v1/quality/trust-gate/dwd_orders")).json()
    assert g3["status"] == "blocked"
    assert g3["ai_allowed"] is False
    pk_blocks = [r for r in g3["blocking_reasons"] if r["rule_type"] == "pk_unique"]
    assert len(pk_blocks) == 1
    assert pk_blocks[0]["metric_value"] == 25.0

    # 4. Null spike + negative pay_amount -> RED BLOCKED + WARNING
    seed_lakehouse(duckdb_path, scenario="null_spike", days=15, orders_per_day=80)
    await client.post("/api/v1/quality/run", json={"table_name": "dwd_orders"})
    g4 = (await client.get("/api/v1/quality/trust-gate/dwd_orders")).json()
    assert g4["status"] == "blocked"
    assert any(r["rule_type"] == "non_negative" for r in g4["blocking_reasons"])

    # 5. Self-heal back to healthy -> GREEN
    seed_lakehouse(duckdb_path, scenario="healthy", days=15, orders_per_day=80)
    await client.post("/api/v1/quality/run", json={"table_name": "dwd_orders"})
    g5 = (await client.get("/api/v1/quality/trust-gate/dwd_orders")).json()
    assert g5["status"] == "healthy"
    assert g5["ai_allowed"] is True
    assert g5["blocking_reasons"] == []
