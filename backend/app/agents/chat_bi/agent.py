from __future__ import annotations

import contextlib
import json
import re
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.agents.chat_bi.chart import build_chart_recommendation
from app.connectors.base import BaseDataConnector
from app.connectors.registry import build_connector
from app.core.cache import TTLCache
from app.core.config import Settings
from app.core.llm import LLMClient
from app.metadata.retriever import HybridRetriever, RetrievalResult
from app.metadata.semantic_schema import (
    QueryFilterSpec,
    QueryOrderSpec,
    SemanticModelSpec,
    SemanticQueryIntent,
)
from app.metadata.sync_service import ensure_default_datasource
from app.models.platform import TableMeta
from app.models.semantic import QueryAuditLogRecord, SemanticModelRecord
from app.sql_engine.compiler import SemanticCompileError, SemanticCompiler

DETAIL_KEYWORDS = ("明细", "详情", "订单列表", "每笔订单", "拉出来", "逐条")
DAYS_RE = re.compile(r"(?:最近|近)\s*(\d+)\s*天")
TOP_N_RE = re.compile(r"(?:前|top)\s*(\d+)", re.IGNORECASE)
TREND_KEYWORDS = ("趋势", "按天", "每日", "每天", "走势")
DESC_KEYWORDS = ("从高到低", "降序", "最高", "最多", "前")
ASC_KEYWORDS = ("从低到高", "升序", "最低", "最少")


def _today_fallback() -> date:
    return datetime.now(UTC).date()


class ChatBIAgent:
    """Capability 1: Trust-gated, semantic-first Chat-to-BI analytical agent."""

    def __init__(
        self,
        settings: Settings,
        retriever: HybridRetriever,
        llm_client: LLMClient,
        cache: TTLCache,
    ) -> None:
        self.settings = settings
        self.retriever = retriever
        self.llm_client = llm_client
        self.cache = cache
        self.compiler = SemanticCompiler(max_limit=settings.query_max_limit)

    async def _load_previous_intent(
        self,
        session: AsyncSession,
        session_id: str,
    ) -> SemanticQueryIntent | None:
        stmt = (
            select(QueryAuditLogRecord)
            .where(
                QueryAuditLogRecord.session_id == session_id,
                QueryAuditLogRecord.mode.in_(["semantic", "detail"]),
            )
            .order_by(desc(QueryAuditLogRecord.id))
            .limit(1)
        )
        prev = (await session.execute(stmt)).scalar_one_or_none()
        if prev is None or not prev.intent_json:
            return None
        try:
            return SemanticQueryIntent.model_validate(prev.intent_json)
        except Exception:  # noqa: BLE001
            return None

    async def _check_trust_gate(
        self,
        session: AsyncSession,
        table_names: list[str],
    ) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]], datetime | None]:
        stmt = (
            select(TableMeta)
            .where(TableMeta.table_name.in_(table_names))
            .options(selectinload(TableMeta.trust_state))
        )
        tables = (await session.execute(stmt)).scalars().all()

        blocking: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        latest_data_at: datetime | None = None

        for tbl in tables:
            if tbl.latest_data_at and (
                latest_data_at is None or tbl.latest_data_at > latest_data_at
            ):
                latest_data_at = tbl.latest_data_at
            ts = tbl.trust_state
            if ts is None:
                warnings.append(
                    {
                        "table": tbl.table_name,
                        "message": f"Table '{tbl.table_name}' has not been quality-profiled yet.",
                    }
                )
                continue
            if ts.status == "blocked":
                for reason in ts.blocking_reasons_json:
                    blocking.append({"table": tbl.table_name, **reason})
            elif ts.status == "warning":
                for reason in ts.warning_reasons_json:
                    warnings.append({"table": tbl.table_name, **reason})

        if blocking:
            return "blocked", blocking, warnings, latest_data_at
        if warnings:
            return "warning", blocking, warnings, latest_data_at
        return "healthy", blocking, warnings, latest_data_at

    def _plan_intent_deterministic(
        self,
        question: str,
        model: SemanticModelSpec,
        retrieval: RetrievalResult,
        latest_date: date,
        prev_intent: SemanticQueryIntent | None,
    ) -> SemanticQueryIntent:
        """Offline planner translating hybrid hits and NL cues into SemanticQueryIntent."""
        dims_by_name = {d.name: d for d in model.dimensions}
        measures_by_name = {m.name: m for m in model.measures}

        is_detail = any(kw in question for kw in DETAIL_KEYWORDS)
        mode: str = "detail" if is_detail else "semantic"

        matched_metrics: list[str] = []
        matched_dims: list[str] = []
        filters: list[QueryFilterSpec] = []
        filtered_fields: set[str] = set()

        # 1. Extract explicit lexical hits for this model
        for hit in retrieval.lexical_hits:
            if hit.target_model != model.name:
                continue
            if hit.target_field in measures_by_name and hit.canonical_value == hit.target_field:
                if hit.target_field not in matched_metrics:
                    matched_metrics.append(hit.target_field)
            elif hit.target_field in dims_by_name:
                if hit.canonical_value != hit.target_field:
                    # Enum/alias value -> WHERE filter (e.g., 华东大区 -> region_name='华东')
                    if hit.target_field not in filtered_fields:
                        filters.append(
                            QueryFilterSpec(
                                field=hit.target_field,
                                op="=",
                                value=hit.canonical_value,
                            )
                        )
                        filtered_fields.add(hit.target_field)
                elif hit.target_field not in matched_dims:
                    matched_dims.append(hit.target_field)

        # 2. Vector fallback if no metrics lexically matched (handles colloquial phrasing)
        if not is_detail and not matched_metrics:
            for vhit in retrieval.vector_hits:
                if (
                    vhit.model_name == model.name
                    and vhit.field_name in measures_by_name
                    and vhit.score >= 0.15
                ):
                    matched_metrics.append(vhit.field_name)
                    break

        # 3. Time-dimension trend cues ("按天" / "趋势")
        is_trend = any(kw in question for kw in TREND_KEYWORDS)
        if (
            is_trend
            and model.default_time_dimension
            and model.default_time_dimension not in matched_dims
        ):
            matched_dims.insert(0, model.default_time_dimension)

        # 4. Relative time window ("最近7天", "昨天", "最近30天")
        time_col = model.default_time_dimension
        if time_col and time_col in dims_by_name:
            m_days = DAYS_RE.search(question)
            if m_days:
                n_days = max(int(m_days.group(1)), 1)
                start_d = latest_date - timedelta(days=n_days - 1)
                filters.append(
                    QueryFilterSpec(
                        field=time_col,
                        op="BETWEEN",
                        value=[start_d.isoformat(), latest_date.isoformat()],
                    )
                )
                filtered_fields.add(time_col)
            elif "昨天" in question:
                yday = latest_date - timedelta(days=1)
                filters.append(QueryFilterSpec(field=time_col, op="=", value=yday.isoformat()))
                filtered_fields.add(time_col)

        # 5. Multi-turn context inheritance (e.g., follow-up trend question)
        if prev_intent and prev_intent.model == model.name:
            if not matched_metrics and not is_detail:
                matched_metrics = list(prev_intent.metrics)
            # Inherit non-conflicting filters from previous turn when question is a follow-up
            for prev_f in prev_intent.filters:
                if prev_f.field not in filtered_fields:
                    filters.append(prev_f)
                    filtered_fields.add(prev_f.field)

        # Remove dimensions that are already equality-filtered unless explicitly grouped
        final_dims = [d for d in matched_dims if d not in filtered_fields or d == time_col]

        if not is_detail and not matched_metrics and model.measures:
            matched_metrics = [model.measures[0].name]

        # 6. Ordering & Limit
        order_by: list[QueryOrderSpec] = []
        if is_trend and time_col:
            order_by.append(QueryOrderSpec(field=time_col, direction="ASC"))
        elif matched_metrics:
            direction = "ASC" if any(k in question for k in ASC_KEYWORDS) else "DESC"
            if any(k in question for k in (*DESC_KEYWORDS, *ASC_KEYWORDS)) or final_dims:
                order_by.append(QueryOrderSpec(field=matched_metrics[0], direction=direction))
        elif is_detail and time_col:
            order_by.append(QueryOrderSpec(field=time_col, direction="DESC"))

        limit = self.settings.query_default_limit
        m_top = TOP_N_RE.search(question)
        if m_top:
            limit = min(int(m_top.group(1)), self.settings.query_max_limit)

        return SemanticQueryIntent(
            mode="detail" if mode == "detail" else "semantic",
            model=model.name,
            metrics=[] if is_detail else matched_metrics,
            dimensions=[] if is_detail else final_dims,
            detail_columns=model.detail_columns if is_detail else [],
            filters=filters,
            order_by=order_by,
            limit=limit,
        )

    async def _plan_intent_with_llm(
        self,
        question: str,
        model: SemanticModelSpec,
        retrieval: RetrievalResult,
        latest_date: date,
        prev_intent: SemanticQueryIntent | None,
    ) -> SemanticQueryIntent:
        system_prompt = (
            "You are dataNoodle's semantic query planner. "
            "Output ONLY valid JSON matching the SemanticQueryIntent schema. "
            "Use ONLY field names present in the provided model spec. "
            "Map colloquial terms to exact canonical enum values from enum_hints."
        )
        user_payload = {
            "question": question,
            "latest_data_date": latest_date.isoformat(),
            "model_spec": model.model_dump(by_alias=True),
            "retrieval_hints": retrieval.to_trace_dict(),
            "previous_turn_intent": prev_intent.model_dump() if prev_intent else None,
            "output_schema": {
                "mode": "semantic | detail",
                "model": model.name,
                "metrics": ["metric_name"],
                "dimensions": ["dimension_name"],
                "detail_columns": ["col_name (only when mode=detail)"],
                "filters": [
                    {"field": "dim_name", "op": "=|!=|>|>=|<|<=|IN|BETWEEN", "value": "..."}
                ],
                "order_by": [{"field": "field_name", "direction": "ASC|DESC"}],
                "limit": 100,
            },
        }
        last_error = ""
        for _attempt in range(2):
            prompt = json.dumps(user_payload, ensure_ascii=False)
            if last_error:
                prompt += f"\nFix validation error from previous attempt: {last_error}"
            raw = await self.llm_client.chat_json(system_prompt, prompt)
            try:
                return SemanticQueryIntent.model_validate(raw)
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc)

        return self._plan_intent_deterministic(
            question, model, retrieval, latest_date, prev_intent
        )

    def _build_deterministic_summary(
        self,
        mode: str,
        rows: list[dict[str, Any]],
        metrics_explained: list[dict[str, Any]],
        dimensions: list[str],
        masked_columns: list[str],
        warning_reasons: list[dict[str, Any]],
    ) -> str:
        prefix = ""
        if warning_reasons:
            warn_text = "；".join(r.get("message", "") for r in warning_reasons[:2])
            prefix = f"⚠️ 数据质量预警：{warn_text}\n"

        if mode == "detail":
            # Privacy redline: NEVER send raw detail rows to external LLM
            mask_note = (
                f"（敏感列 {', '.join(masked_columns)} 已按角色策略脱敏）"
                if masked_columns
                else ""
            )
            return f"{prefix}已为您返回 {len(rows)} 条受控明细记录{mask_note}，支持表格筛选与导出。"

        if not rows:
            return f"{prefix}未查询到符合当前筛选条件的数据，请检查时间范围或过滤条件。"

        m_labels = {m["name"]: m["label"] for m in metrics_explained}
        top_row = rows[0]
        if dimensions:
            dim = dimensions[0]
            parts = [
                f"{m_labels.get(m['name'], m['name'])}为 {top_row.get(m['name'])}"
                for m in metrics_explained
            ]
            return (
                f"{prefix}共查询到 {len(rows)} 组结果。"
                f"排名首位的 {dim}={top_row.get(dim)}，其中 {'，'.join(parts)}。"
            )
        parts = [
            f"{m_labels.get(m['name'], m['name'])}为 {top_row.get(m['name'])}"
            for m in metrics_explained
        ]
        return f"{prefix}汇总结果：{'，'.join(parts)}。"

    async def ask(
        self,
        session: AsyncSession,
        *,
        question: str,
        session_id: str = "default",
        user_role: str = "analyst",
        connector: BaseDataConnector | None = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()

        if not self.retriever.is_loaded:
            await self.retriever.reload(session)

        # Step 1: Two-path hybrid recall
        retrieval = await self.retriever.retrieve(question, top_k_models=2)
        if not retrieval.candidate_models:
            return {
                "status": "no_match",
                "answer": (
                    "未在已认证语义模型中匹配到相关指标或维度，"
                    "请先同步语义配置或补充业务词典。"
                ),
                "retrieval_trace": retrieval.to_trace_dict(),
            }

        top_model_name = retrieval.candidate_models[0]
        model_rec = (
            await session.execute(
                select(SemanticModelRecord).where(SemanticModelRecord.name == top_model_name)
            )
        ).scalar_one_or_none()
        if model_rec is None:
            raise ValueError(f"Semantic model '{top_model_name}' not found in database.")
        model_spec = SemanticModelSpec.model_validate(model_rec.spec_json)

        # Step 2: Check L3 Trust Gate on involved physical tables
        all_phys_tables = [model_spec.source.table, *[j.target_table for j in model_spec.joins]]
        trust_status, blocking_reasons, warning_reasons, latest_data_at = (
            await self._check_trust_gate(session, all_phys_tables)
        )

        if trust_status == "blocked":
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            block_msgs = "；".join(r.get("message", "") for r in blocking_reasons)
            audit = QueryAuditLogRecord(
                session_id=session_id,
                user_role=user_role,
                question=question,
                mode="blocked",
                trust_status="blocked",
                intent_json={"candidate_model": top_model_name},
                compiled_sql=None,
                row_count=0,
                elapsed_ms=elapsed_ms,
                cache_hit=False,
            )
            session.add(audit)
            await session.commit()
            await session.refresh(audit)
            return {
                "status": "blocked",
                "audit_log_id": audit.id,
                "mode": "blocked",
                "trust_gate": {
                    "status": "blocked",
                    "ai_allowed": False,
                    "blocking_reasons": blocking_reasons,
                    "warning_reasons": warning_reasons,
                },
                "answer": f"🔴 已触发数据质量门禁熔断，暂停自动出数：{block_msgs}",
                "retrieval_trace": retrieval.to_trace_dict(),
            }

        # Step 3: Intent planning (LLM structured output or deterministic fallback)
        prev_intent = await self._load_previous_intent(session, session_id)
        latest_date = latest_data_at.date() if latest_data_at else _today_fallback()

        if self.llm_client.is_configured:
            intent = await self._plan_intent_with_llm(
                question, model_spec, retrieval, latest_date, prev_intent
            )
        else:
            intent = self._plan_intent_deterministic(
                question, model_spec, retrieval, latest_date, prev_intent
            )

        # Step 4: Compile SQL deterministically with RLS/CLS & read-only guardrails
        ds = await ensure_default_datasource(session, self.settings)
        conn = connector or build_connector(
            ds.connector_type,
            ds.config_json,
            max_limit=self.settings.query_max_limit,
        )

        try:
            compiled = self.compiler.compile(
                model_spec,
                intent,
                user_role=user_role,
                target_dialect=conn.dialect,
            )
        except SemanticCompileError as exc:
            return {
                "status": "validation_error",
                "mode": intent.mode,
                "answer": f"查询未通过安全/语义校验：{exc}",
                "intent": intent.model_dump(),
                "retrieval_trace": retrieval.to_trace_dict(),
            }

        # Step 5: Snapshot-bound cache lookup & push-down query execution
        snapshot_tag = latest_data_at.isoformat() if latest_data_at else "unknown"
        cache_key = TTLCache.make_key(compiled.sql, user_role, snapshot_tag)
        cached = self.cache.get(cache_key)
        cache_hit = cached is not None

        if cache_hit:
            columns, rows = cached["columns"], cached["rows"]
        else:
            query_res = await conn.execute_query(
                compiled.sql,
                limit=intent.limit,
                offset=intent.offset,
                timeout_seconds=self.settings.query_default_timeout_seconds,
            )
            columns, rows = query_res.columns, query_res.rows
            self.cache.set(cache_key, {"columns": columns, "rows": rows})

        # Step 6: Chart recommendation + Privacy-safe answer summary + Audit log
        chart = build_chart_recommendation(
            mode=intent.mode,
            dimensions=intent.dimensions,
            metrics=intent.metrics,
            rows=rows,
        )
        answer = self._build_deterministic_summary(
            mode=intent.mode,
            rows=rows,
            metrics_explained=compiled.metrics_explained,
            dimensions=intent.dimensions,
            masked_columns=compiled.masked_columns,
            warning_reasons=warning_reasons,
        )
        # Only optionally polish via external LLM for aggregated semantic mode (NEVER detail rows!)
        if self.llm_client.is_configured and intent.mode == "semantic" and rows:
            with contextlib.suppress(Exception):
                answer = await self.llm_client.chat_text(
                    "你是专业的数据分析师，仅根据提供的真实查询结果用2句中文总结核心结论，严禁编造数字。",
                    json.dumps(
                        {
                            "question": question,
                            "warnings": warning_reasons,
                            "metrics": compiled.metrics_explained,
                            "rows_top_10": rows[:10],
                        },
                        ensure_ascii=False,
                        default=str,
                    ),
                )

        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        audit = QueryAuditLogRecord(
            session_id=session_id,
            user_role=user_role,
            question=question,
            mode=intent.mode,
            trust_status=trust_status,
            intent_json=intent.model_dump(),
            compiled_sql=compiled.sql,
            row_count=len(rows),
            elapsed_ms=elapsed_ms,
            cache_hit=cache_hit,
        )
        session.add(audit)
        await session.commit()
        await session.refresh(audit)

        return {
            "status": "ok",
            "audit_log_id": audit.id,
            "mode": intent.mode,
            "trust_gate": {
                "status": trust_status,
                "ai_allowed": True,
                "requires_warning": trust_status == "warning",
                "latest_data_at": latest_data_at.isoformat() if latest_data_at else None,
                "blocking_reasons": blocking_reasons,
                "warning_reasons": warning_reasons,
            },
            "answer": answer,
            "intent": intent.model_dump(),
            "compiled_sql": compiled.sql,
            "dialect": compiled.target_dialect,
            "tables_used": compiled.tables_used,
            "applied_rls": compiled.applied_rls,
            "masked_columns": compiled.masked_columns,
            "metrics_explained": compiled.metrics_explained,
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "cache_hit": cache_hit,
            "elapsed_ms": elapsed_ms,
            "chart": chart,
            "retrieval_trace": retrieval.to_trace_dict(),
        }
