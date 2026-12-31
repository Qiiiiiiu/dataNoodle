from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.agents.chat_bi.agent import ChatBIAgent
from app.agents.doc_gen.generator import DataSpecGenerator
from app.agents.req_to_sql.copilot import ReqToSQLCopilot
from app.api.v1.router import router as v1_router
from app.connectors.registry import build_connector
from app.core.cache import TTLCache
from app.core.config import Settings, get_settings
from app.core.database import DatabaseManager
from app.core.llm import EmbeddingProvider, LLMClient
from app.metadata.index_sync import IndexSyncService
from app.metadata.retriever import HybridRetriever
from app.metadata.sync_service import ensure_default_datasource


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        db_manager = DatabaseManager(app_settings.resolved_db_url(), echo=False)
        await db_manager.init_models()

        embedder = EmbeddingProvider(app_settings)
        llm_client = LLMClient(app_settings)
        cache = TTLCache(default_ttl_seconds=app_settings.cache_ttl_seconds)
        retriever = HybridRetriever(embedder)
        index_sync = IndexSyncService(app_settings, embedder, retriever)
        chat_agent = ChatBIAgent(app_settings, retriever, llm_client, cache)
        doc_generator = DataSpecGenerator(llm_client, index_sync)
        sql_copilot = ReqToSQLCopilot(app_settings, retriever, llm_client)

        async with db_manager.session_factory() as session:
            await ensure_default_datasource(session, app_settings)
            await retriever.reload(session)

        application.state.settings = app_settings
        application.state.db_manager = db_manager
        application.state.embedder = embedder
        application.state.llm_client = llm_client
        application.state.cache = cache
        application.state.retriever = retriever
        application.state.index_sync = index_sync
        application.state.chat_agent = chat_agent
        application.state.doc_generator = doc_generator
        application.state.sql_copilot = sql_copilot
        try:
            yield
        finally:
            await db_manager.close()

    app = FastAPI(
        title="dataNoodle API",
        version="0.3.0",
        description=(
            "Lightweight Cloud-Delegated AI Data Context, Quality Gate & Analytics Platform"
        ),
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(v1_router)

    @app.get("/health", tags=["system"])
    async def health(request: Request) -> dict[str, Any]:
        db_status = await request.app.state.db_manager.check_health()
        connector = build_connector(
            "duckdb_mock",
            {"db_path": str(request.app.state.settings.resolved_duckdb_path())},
            max_limit=request.app.state.settings.query_max_limit,
        )
        conn_status = await connector.health_check()
        is_ok = db_status.get("connected") and conn_status.get("connected")
        overall = "ok" if is_ok else "degraded"
        llm_mode = (
            "remote_api" if request.app.state.llm_client.is_configured else "local_fallback"
        )
        return {
            "status": overall,
            "app_db": db_status,
            "upstream_connector": conn_status,
            "llm_mode": llm_mode,
        }

    return app


app = create_app()
