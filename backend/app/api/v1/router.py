from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.agents.chat_bi.agent import ChatBIAgent
from app.agents.doc_gen.generator import DataSpecGenerator
from app.agents.req_to_sql.copilot import ReqToSQLCopilot
from app.api.v1.schemas import (
    CertifyDocRequest,
    ChatAskRequest,
    ChatFeedbackRequest,
    DataSourceOut,
    FeedbackTermRequest,
    GenerateSqlDocRequest,
    MetricDocDetailOut,
    MetricDocSummaryOut,
    QualityRunRequest,
    SemanticModelOut,
    SqlCopilotRequest,
    TableMetaOut,
    TrustGateResponse,
)
from app.connectors.sql_guard import SQLGuardError
from app.core.config import Settings
from app.metadata.index_sync import IndexSyncService, sync_enum_profiles_only
from app.metadata.sync_service import MetadataSyncService, ensure_default_datasource
from app.models.platform import DataSource, TableMeta
from app.models.semantic import MetricDocumentRecord, QueryAuditLogRecord, SemanticModelRecord
from app.quality.profiler import QualityProfilerService

router = APIRouter(prefix="/api/v1", tags=["dataNoodle-v1"])


async def get_db_session(request: Request):
    db_manager = request.app.state.db_manager
    async for session in db_manager.get_session():
        yield session


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


# --- Phase 1 Endpoints: Data Sources, L1 Metadata, L3 Quality & Trust Gate ---


@router.get("/datasources", response_model=list[DataSourceOut])
async def list_datasources(
    session: AsyncSession = Depends(get_db_session),
) -> list[DataSource]:
    rows = (await session.execute(select(DataSource).order_by(DataSource.id))).scalars().all()
    return list(rows)


@router.post("/metadata/sync")
async def sync_metadata(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    ds = await ensure_default_datasource(session, settings)
    service = MetadataSyncService(settings)
    try:
        return await service.sync_datasource(session, ds)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/metadata/tables", response_model=list[TableMetaOut])
async def list_tables(
    session: AsyncSession = Depends(get_db_session),
) -> list[TableMeta]:
    stmt = (
        select(TableMeta)
        .options(
            selectinload(TableMeta.columns),
            selectinload(TableMeta.enum_profiles),
            selectinload(TableMeta.trust_state),
        )
        .order_by(TableMeta.table_name)
    )
    rows = (await session.execute(stmt)).scalars().all()
    return list(rows)


@router.get("/metadata/tables/{table_name}", response_model=TableMetaOut)
async def get_table_detail(
    table_name: str,
    session: AsyncSession = Depends(get_db_session),
) -> TableMeta:
    stmt = (
        select(TableMeta)
        .where(TableMeta.table_name == table_name)
        .options(
            selectinload(TableMeta.columns),
            selectinload(TableMeta.enum_profiles),
            selectinload(TableMeta.trust_state),
        )
    )
    table = (await session.execute(stmt)).scalar_one_or_none()
    if table is None:
        raise HTTPException(
            status_code=404,
            detail=f"Table '{table_name}' not found. Sync metadata first.",
        )
    return table


@router.post("/quality/run")
async def run_quality_checks(
    request: Request,
    payload: QualityRunRequest | None = None,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    ds = await ensure_default_datasource(session, settings)
    profiler = QualityProfilerService(settings)
    table_filter = payload.table_name if payload else None
    try:
        result = await profiler.run_for_datasource(session, ds, table_name=table_filter)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    # Automatically sync any newly profiled enum values into the lexical dictionary
    retriever = request.app.state.retriever
    added_enums = await sync_enum_profiles_only(session, retriever)
    result["synced_new_enum_terms"] = added_enums
    return result


@router.get("/quality/trust-gate/{table_name}", response_model=TrustGateResponse)
async def get_trust_gate(
    table_name: str,
    session: AsyncSession = Depends(get_db_session),
) -> TrustGateResponse:
    stmt = (
        select(TableMeta)
        .where(TableMeta.table_name == table_name)
        .options(selectinload(TableMeta.trust_state))
    )
    table = (await session.execute(stmt)).scalar_one_or_none()
    if table is None:
        raise HTTPException(status_code=404, detail=f"Table '{table_name}' not found.")

    trust = table.trust_state
    if trust is None:
        return TrustGateResponse(
            table_name=table.table_name,
            status="warning",
            ai_allowed=True,
            requires_warning=True,
            summary="No quality checks have been executed for this table yet.",
            latest_data_at=table.latest_data_at,
            blocking_reasons=[],
            warning_reasons=[{"message": "Table has not been profiled yet."}],
            executed_sql_count=0,
            last_checked_at=None,
        )

    return TrustGateResponse(
        table_name=table.table_name,
        status=trust.status,
        ai_allowed=(trust.status != "blocked"),
        requires_warning=(trust.status == "warning"),
        summary=trust.summary,
        latest_data_at=table.latest_data_at,
        blocking_reasons=trust.blocking_reasons_json,
        warning_reasons=trust.warning_reasons_json,
        executed_sql_count=trust.executed_sql_count,
        last_checked_at=trust.last_checked_at,
    )


# --- Phase 2 Endpoints: Semantic Config Sync, Chat-to-BI (Cap 1), Data Spec Docs (Cap 3) ---


@router.post("/semantic/sync")
async def sync_semantic_index(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    sync_service: IndexSyncService = request.app.state.index_sync
    return await sync_service.sync_all(session)


@router.get("/semantic/models", response_model=list[SemanticModelOut])
async def list_semantic_models(
    session: AsyncSession = Depends(get_db_session),
) -> list[SemanticModelRecord]:
    stmt = (
        select(SemanticModelRecord)
        .options(selectinload(SemanticModelRecord.fields))
        .order_by(SemanticModelRecord.name)
    )
    rows = (await session.execute(stmt)).scalars().all()
    return list(rows)


@router.post("/semantic/feedback-term")
async def add_feedback_term(
    payload: FeedbackTermRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    sync_service: IndexSyncService = request.app.state.index_sync
    return await sync_service.register_feedback_term(
        session,
        term=payload.term,
        target_model=payload.target_model,
        target_field=payload.target_field,
        canonical_value=payload.canonical_value,
    )


@router.post("/chat/ask")
async def chat_ask(
    payload: ChatAskRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    agent: ChatBIAgent = request.app.state.chat_agent
    try:
        return await agent.ask(
            session,
            question=payload.question,
            session_id=payload.session_id,
            user_role=payload.user_role,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/chat/feedback")
async def chat_feedback(
    payload: ChatFeedbackRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    audit = (
        await session.execute(
            select(QueryAuditLogRecord).where(QueryAuditLogRecord.id == payload.audit_log_id)
        )
    ).scalar_one_or_none()
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Audit log {payload.audit_log_id} not found.")

    audit.feedback = payload.feedback
    audit.feedback_note = payload.note
    await session.commit()

    term_registered = None
    if payload.register_term is not None:
        sync_service: IndexSyncService = request.app.state.index_sync
        term_registered = await sync_service.register_feedback_term(
            session,
            term=payload.register_term.term,
            target_model=payload.register_term.target_model,
            target_field=payload.register_term.target_field,
            canonical_value=payload.register_term.canonical_value,
        )

    return {
        "audit_log_id": audit.id,
        "feedback": audit.feedback,
        "term_registered": term_registered,
    }


@router.post("/docs/generate-from-sql")
async def generate_sql_spec_doc(
    payload: GenerateSqlDocRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    generator: DataSpecGenerator = request.app.state.doc_generator
    try:
        return await generator.generate_from_sql(
            session,
            doc_key=payload.doc_key,
            title=payload.title,
            sql=payload.sql,
            dialect=payload.dialect,
        )
    except SQLGuardError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/docs/generate-from-table/{table_name}")
async def generate_table_dict_doc(
    table_name: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    generator: DataSpecGenerator = request.app.state.doc_generator
    try:
        return await generator.generate_from_table(session, table_name=table_name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/docs", response_model=list[MetricDocSummaryOut])
async def list_metric_docs(
    session: AsyncSession = Depends(get_db_session),
) -> list[MetricDocumentRecord]:
    rows = (
        (
            await session.execute(
                select(MetricDocumentRecord).order_by(MetricDocumentRecord.updated_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


@router.get("/docs/{doc_key:path}", response_model=MetricDocDetailOut)
async def get_metric_doc(
    doc_key: str,
    session: AsyncSession = Depends(get_db_session),
) -> MetricDocumentRecord:
    rec = (
        await session.execute(
            select(MetricDocumentRecord).where(MetricDocumentRecord.doc_key == doc_key)
        )
    ).scalar_one_or_none()
    if rec is None:
        raise HTTPException(status_code=404, detail=f"Document '{doc_key}' not found.")
    return rec


@router.post("/docs/{doc_key:path}/certify")
async def certify_metric_doc(
    doc_key: str,
    payload: CertifyDocRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    generator: DataSpecGenerator = request.app.state.doc_generator
    try:
        return await generator.certify_document(
            session,
            doc_key=doc_key,
            register_terms=[t.model_dump() for t in payload.register_terms],
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# --- Phase 3 Endpoints: Req-to-SQL Copilot (Cap 2) ---


@router.post("/sql-copilot/analyze")
async def analyze_requirement_to_sql(
    payload: SqlCopilotRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    copilot: ReqToSQLCopilot = request.app.state.sql_copilot
    try:
        return await copilot.analyze_and_generate(
            session,
            requirement=payload.requirement,
            target_dialect=payload.target_dialect,
            clarifications=payload.clarifications,
            use_defaults=payload.use_defaults,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
