from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml
from httpx import ASGITransport, AsyncClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.seed_demo_lakehouse import seed_lakehouse  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.metadata.semantic_schema import (  # noqa: E402
    QueryFilterSpec,
    SemanticModelFile,
    SemanticQueryIntent,
)
from app.sql_engine.compiler import SemanticCompileError, SemanticCompiler  # noqa: E402


@pytest.fixture
async def phase2_env(tmp_path: Path):
    duckdb_path = tmp_path / "demo_lakehouse.duckdb"
    sqlite_path = tmp_path / "noodle_app.db"
    seed_lakehouse(duckdb_path, scenario="healthy", days=15, orders_per_day=80)

    settings = Settings(
        app_db_url=f"sqlite+aiosqlite:///{sqlite_path.as_posix()}",
        demo_duckdb_path=str(duckdb_path),
        semantic_models_dir=str(REPO_ROOT / "semantic_models"),
        llm_api_key="",  # Force deterministic local mode in CI
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Bootstrap L1 metadata + L3 quality/enums + L2 semantic index
            assert (await client.post("/api/v1/metadata/sync")).status_code == 200
            assert (await client.post("/api/v1/quality/run")).status_code == 200
            yield client, duckdb_path


def test_semantic_compiler_minimal_joins_rls_cls_and_dialects() -> None:
    raw = yaml.safe_load(
        (REPO_ROOT / "semantic_models" / "sales" / "orders.yml").read_text(encoding="utf-8")
    )
    spec = SemanticModelFile.model_validate(raw).model
    compiler = SemanticCompiler()

    # 1. Minimal JOIN: channel + gmv only needs dwd_orders (no dim_regions / dim_products join)
    intent_min = SemanticQueryIntent(
        mode="semantic",
        model="fct_orders",
        metrics=["gmv", "avg_order_value"],
        dimensions=["channel"],
    )
    compiled = compiler.compile(spec, intent_min, user_role="analyst", target_dialect="duckdb")
    assert compiled.tables_used == ["dwd_orders"]
    assert "JOIN" not in compiled.sql.upper()
    assert "NULLIF" in compiled.sql.upper()

    # Multi-dialect compile to Doris & Trino
    compiled_doris = compiler.compile(spec, intent_min, user_role="analyst", target_dialect="doris")
    compiled_trino = compiler.compile(spec, intent_min, user_role="analyst", target_dialect="trino")
    assert "SELECT" in compiled_doris.sql.upper()
    assert "SELECT" in compiled_trino.sql.upper()

    # 2. RLS automatically injects dim_regions join & filter for east_china_ops
    compiled_rls = compiler.compile(
        spec, intent_min, user_role="east_china_ops", target_dialect="duckdb"
    )
    assert "dim_regions" in compiled_rls.tables_used
    assert len(compiled_rls.applied_rls) == 1
    assert "华东" in compiled_rls.sql

    # 3. Detail mode requires filters
    with pytest.raises(SemanticCompileError):
        compiler.compile(
            spec,
            SemanticQueryIntent(mode="detail", model="fct_orders"),
            user_role="analyst",
        )

    # 4. Detail mode CLS masking for analyst vs raw for admin
    detail_intent = SemanticQueryIntent(
        mode="detail",
        model="fct_orders",
        detail_columns=["order_id", "customer_phone"],
        filters=[QueryFilterSpec(field="region_name", op="=", value="华东")],
    )
    masked = compiler.compile(spec, detail_intent, user_role="analyst")
    assert "customer_phone" in masked.masked_columns
    assert "****" in masked.sql

    unmasked = compiler.compile(spec, detail_intent, user_role="admin")
    assert unmasked.masked_columns == []
    assert "****" not in unmasked.sql


async def test_semantic_index_sync_hash_diff_idempotency(phase2_env) -> None:
    client, _ = phase2_env

    # First sync computes embeddings
    s1 = (await client.post("/api/v1/semantic/sync")).json()
    assert "fct_orders" in s1["synced_models"]
    assert s1["broken_models"] == []
    assert s1["embeddings_computed"] > 0
    assert s1["embeddings_skipped"] == 0
    assert s1["terms_indexed"] > 10

    # Second sync skips all unchanged embeddings (0 wasted API calls)
    s2 = (await client.post("/api/v1/semantic/sync")).json()
    assert s2["embeddings_computed"] == 0
    assert s2["embeddings_skipped"] == s1["embeddings_computed"]

    models = (await client.get("/api/v1/semantic/models")).json()
    assert len(models) == 1
    assert models[0]["name"] == "fct_orders"
    assert models[0]["status"] == "certified"


async def test_chat_bi_multiturn_cache_detail_masking_and_trust_gate(phase2_env) -> None:
    client, duckdb_path = phase2_env
    await client.post("/api/v1/semantic/sync")

    q1 = "帮我看看最近 7 天华东大区各个品类的成交额和客单价，按成交额从高到低排"
    r1 = (
        await client.post(
            "/api/v1/chat/ask",
            json={"question": q1, "session_id": "sess-1", "user_role": "analyst"},
        )
    ).json()

    assert r1["status"] == "ok"
    assert r1["mode"] == "semantic"
    assert r1["trust_gate"]["status"] == "healthy"
    assert r1["cache_hit"] is False
    assert r1["row_count"] > 0
    assert r1["chart"]["chart_type"] == "bar_line"
    assert set(r1["intent"]["metrics"]) == {"gmv", "avg_order_value"}
    assert "product_category" in r1["intent"]["dimensions"]
    # Verify descending GMV order
    gmvs = [row["gmv"] for row in r1["rows"]]
    assert gmvs == sorted(gmvs, reverse=True)

    # Identical repeat query hits snapshot-bound TTL cache
    r1_cached = (
        await client.post(
            "/api/v1/chat/ask",
            json={"question": q1, "session_id": "sess-1", "user_role": "analyst"},
        )
    ).json()
    assert r1_cached["cache_hit"] is True
    assert r1_cached["rows"] == r1["rows"]

    # Turn 2: multi-turn trend follow-up inherits region & date range
    r2 = (
        await client.post(
            "/api/v1/chat/ask",
            json={
                "question": "把数码电子拉成按天的趋势看看",
                "session_id": "sess-1",
                "user_role": "analyst",
            },
        )
    ).json()
    assert r2["status"] == "ok"
    assert r2["chart"]["chart_type"] == "line"
    assert "order_date" in r2["intent"]["dimensions"]
    filter_map = {f["field"]: f["value"] for f in r2["intent"]["filters"]}
    assert filter_map["region_name"] == "华东"
    assert filter_map["product_category"] == "数码电子"

    # Detail query mode: masked phone for analyst + table chart
    r_detail = (
        await client.post(
            "/api/v1/chat/ask",
            json={
                "question": "把最近 7 天华东大区的订单明细拉出来，前 10 条",
                "session_id": "sess-detail",
                "user_role": "analyst",
            },
        )
    ).json()
    assert r_detail["status"] == "ok"
    assert r_detail["mode"] == "detail"
    assert r_detail["chart"]["chart_type"] == "table"
    assert r_detail["row_count"] <= 10
    assert "customer_phone" in r_detail["masked_columns"]
    assert all("****" in str(row["customer_phone"]) for row in r_detail["rows"])

    # Trust Gate RED BLOCKED stops Chat-to-BI cleanly
    seed_lakehouse(duckdb_path, scenario="duplicate_pk", days=15, orders_per_day=80)
    await client.post("/api/v1/quality/run", json={"table_name": "dwd_orders"})

    r_blocked = (
        await client.post(
            "/api/v1/chat/ask",
            json={"question": q1, "session_id": "sess-blocked", "user_role": "analyst"},
        )
    ).json()
    assert r_blocked["status"] == "blocked"
    assert r_blocked["trust_gate"]["ai_allowed"] is False
    assert "熔断" in r_blocked["answer"]


async def test_capability3_data_spec_diff_and_flywheel_to_chat(phase2_env) -> None:
    client, _ = phase2_env
    await client.post("/api/v1/semantic/sync")

    sql_v1 = """
    SELECT
        dim_regions.region_name AS region,
        SUM(dwd_orders.pay_amount) AS net_gmv,
        COUNT(DISTINCT dwd_orders.order_id) AS valid_orders
    FROM dwd_orders
    LEFT JOIN dim_regions ON dwd_orders.region_id = dim_regions.region_id
    WHERE dwd_orders.order_status IN ('PAID', 'COMPLETED')
      AND dwd_orders.is_test_user = FALSE
    GROUP BY dim_regions.region_name
    """
    d1 = (
        await client.post(
            "/api/v1/docs/generate-from-sql",
            json={"doc_key": "sql:regional_net_gmv", "title": "大区净成交额口径", "sql": sql_v1},
        )
    ).json()
    assert d1["version"] == 1
    assert d1["status"] == "draft"
    assert "dwd_orders" in d1["ast_summary"]["source_tables"]
    assert "dim_regions" in d1["ast_summary"]["source_tables"]
    assert any(f["is_exclusion"] for f in d1["ast_summary"]["filters"])
    assert "数据口径说明书：大区净成交额口径" in d1["markdown_content"]

    # v2 adds an exclusion rule -> verify unified diff generated
    sql_v2 = sql_v1.replace(
        "GROUP BY dim_regions.region_name",
        "AND dwd_orders.channel != 'H5'\nGROUP BY dim_regions.region_name",
    )
    d2 = (
        await client.post(
            "/api/v1/docs/generate-from-sql",
            json={"doc_key": "sql:regional_net_gmv", "title": "大区净成交额口径", "sql": sql_v2},
        )
    ).json()
    assert d2["version"] == 2
    assert "H5" in d2["diff_from_previous"]

    # Table asset dictionary generation
    tdoc = (await client.post("/api/v1/docs/generate-from-table/dim_users")).json()
    assert tdoc["doc_type"] == "table_dict"
    assert "customer_phone" in tdoc["ast_summary"]["sensitive_columns"]
    assert "user_segment" in tdoc["ast_summary"]["enum_profiled_columns"]

    # Certify doc & register new business synonym ("净流水" -> gmv), then test immediate recall!
    cert = (
        await client.post(
            "/api/v1/docs/sql:regional_net_gmv/certify",
            json={
                "register_terms": [
                    {
                        "term": "净流水",
                        "target_model": "fct_orders",
                        "target_field": "gmv",
                        "canonical_value": "gmv",
                    }
                ]
            },
        )
    ).json()
    assert cert["status"] == "certified"
    assert "净流水" in cert["registered_terms"]

    chat_res = (
        await client.post(
            "/api/v1/chat/ask",
            json={
                "question": "最近 7 天华东大区各品类的净流水",
                "session_id": "sess-flywheel",
                "user_role": "analyst",
            },
        )
    ).json()
    assert chat_res["status"] == "ok"
    assert "gmv" in chat_res["intent"]["metrics"]
    assert any(h["term"] == "净流水" for h in chat_res["retrieval_trace"]["lexical_hits"])
