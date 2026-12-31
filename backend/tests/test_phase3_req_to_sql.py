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
async def phase3_env(tmp_path: Path):
    duckdb_path = tmp_path / "demo_lakehouse.duckdb"
    sqlite_path = tmp_path / "noodle_app.db"
    seed_lakehouse(duckdb_path, scenario="healthy", days=30, orders_per_day=120)

    settings = Settings(
        app_db_url=f"sqlite+aiosqlite:///{sqlite_path.as_posix()}",
        demo_duckdb_path=str(duckdb_path),
        semantic_models_dir=str(REPO_ROOT / "semantic_models"),
        llm_api_key="",
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.post("/api/v1/metadata/sync")).status_code == 200
            assert (await client.post("/api/v1/quality/run")).status_code == 200
            assert (await client.post("/api/v1/semantic/sync")).status_code == 200
            yield client


async def test_req_to_sql_clarification_cte_explain_dbt_and_doc_handoff(phase3_env) -> None:
    client = phase3_env
    req = "帮我拉取近 30 天华东区高价值复购用户的分析宽表"

    # 1. First call detects ambiguities and asks structured clarification questions
    r1 = (
        await client.post(
            "/api/v1/sql-copilot/analyze",
            json={"requirement": req, "target_dialect": "duckdb"},
        )
    ).json()
    assert r1["status"] == "needs_clarification"
    q_keys = {q["key"] for q in r1["clarification_questions"]}
    assert {"high_value_definition", "repurchase_definition", "order_scope"}.issubset(q_keys)

    # 2. Provide clarifications -> generates multi-CTE SQL + passes EXPLAIN & LIMIT 10 sample
    r2 = (
        await client.post(
            "/api/v1/sql-copilot/analyze",
            json={
                "requirement": req,
                "target_dialect": "duckdb",
                "clarifications": {
                    "high_value_definition": "累计实付金额 >= 2000 元（推荐）",
                    "repurchase_definition": "统计周期内有效订单数 >= 2 单（推荐）",
                    "order_scope": "仅保留 PAID/COMPLETED 且剔除测试账号（推荐）",
                },
            },
        )
    ).json()
    assert r2["status"] == "ready"
    assert "WITH" in r2["generated_sql"].upper()
    assert "filtered_orders" in r2["generated_sql"]
    assert "user_metrics" in r2["generated_sql"]
    assert r2["verification"]["readonly_ast_passed"] is True
    assert r2["verification"]["explain_valid"] is True
    assert 0 < r2["verification"]["sample_row_count"] <= 10
    assert len(r2["sample_preview"]["rows"]) == r2["verification"]["sample_row_count"]
    assert "models/marts/" in r2["dbt_artifact"]["model_file"]
    assert "data_tests:" in r2["dbt_artifact"]["schema_yml"]
    assert len(r2["suggested_quality_checks"]) > 0

    # 3. Seamless handoff into Capability 3 (generate official spec doc from generated SQL)
    doc = (
        await client.post(
            "/api/v1/docs/generate-from-sql",
            json={
                "doc_key": f"sql:{r2['model_name']}",
                "title": "华东高价值复购用户宽表口径",
                "sql": r2["generated_sql"],
                "dialect": "duckdb",
            },
        )
    ).json()
    assert doc["version"] == 1
    assert "dwd_orders" in doc["ast_summary"]["source_tables"]


async def test_req_to_sql_doris_dialect_with_defaults(phase3_env) -> None:
    client = phase3_env
    res = (
        await client.post(
            "/api/v1/sql-copilot/analyze",
            json={
                "requirement": "统计近 15 天各地区、各品类、各渠道的销售订单和客单价",
                "target_dialect": "doris",
                "use_defaults": True,
            },
        )
    ).json()
    assert res["status"] == "ready"
    assert res["target_dialect"] == "doris"
    assert res["verification"]["explain_valid"] is True
    assert res["verification"]["sample_row_count"] > 0
