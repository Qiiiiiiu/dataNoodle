from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.llm import LLMClient
from app.metadata.index_sync import IndexSyncService
from app.models.platform import TableMeta
from app.models.semantic import MetricDocumentRecord
from app.sql_engine.ast_extractor import compute_markdown_diff, extract_sql_spec_ast


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _render_sql_spec_markdown(
    title: str,
    sql: str,
    ast_info: dict[str, Any],
) -> str:
    source_tables = ", ".join(f"`{t}`" for t in ast_info["source_tables"]) or "无"
    granularity = ", ".join(f"`{g}`" for g in ast_info["group_by"]) or "明细行级（未聚合）"

    lines = [
        f"# 数据口径说明书：{title}",
        "",
        "## 1. 基础信息与数据来源",
        f"- **来源物理表**：{source_tables}",
        f"- **统计粒度（GROUP BY）**：{granularity}",
        f"- **SQL 方言**：`{ast_info['dialect']}`",
    ]
    if ast_info["ctes"]:
        lines.append(f"- **中间临时步骤（CTE）**：{', '.join(f'`{c}`' for c in ast_info['ctes'])}")

    lines.extend(["", "## 2. 表关联逻辑（JOIN）"])
    if ast_info["joins"]:
        for j in ast_info["joins"]:
            lines.append(f"- `{j['join_type']} JOIN {j['target']}` ON `{j['on']}`")
    else:
        lines.append("- 单表查询，无关联表。")

    lines.extend(["", "## 3. 过滤与剔除规则（WHERE / HAVING）"])
    if ast_info["filters"]:
        for f in ast_info["filters"]:
            tag = "【剔除/限定规则】" if f["is_exclusion"] else "【常规过滤】"
            lines.append(f"- {tag} `{f['scope']}`: `{f['expression']}`")
    else:
        lines.append("- 无显式过滤条件。")

    lines.extend(
        [
            "",
            "## 4. 输出字段与指标口径明细",
            "| 字段/指标名 | 类型 | 计算表达式 | 聚合函数 | 引用上游列 |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for col in ast_info["output_columns"]:
        ctype = "指标 (Metric)" if col["is_metric"] else "维度/属性"
        aggs = ", ".join(col["aggregations"]) or "-"
        refs = ", ".join(f"`{r}`" for r in col["referenced_columns"]) or "-"
        expr_clean = col["expression"].replace("|", "\\|").replace("\n", " ")
        lines.append(f"| `{col['name']}` | {ctype} | `{expr_clean}` | {aggs} | {refs} |")

    lines.extend(["", "## 5. 原始参考 SQL", "```sql", sql.strip(), "```"])
    return "\n".join(lines)


def _render_table_dict_markdown(table: TableMeta) -> str:
    enum_by_col = {p.column_name: p for p in table.enum_profiles}
    trust_label = table.trust_state.status if table.trust_state else "unprofiled"
    latest_str = table.latest_data_at.isoformat() if table.latest_data_at else "未知"

    lines = [
        f"# 数据表资产字典：`{table.schema_name}.{table.table_name}`",
        "",
        "## 1. 表级概览",
        f"- **表类型**：`{table.table_type}`",
        f"- **估算行数**：`{table.row_count}`",
        f"- **推测主键列**：`{table.primary_key_column or '未识别'}`",
        f"- **时间分区/新鲜度列**：`{table.time_column or '未识别'}`",
        f"- **最新数据时间**：`{latest_str}`",
        f"- **当前质量门禁状态（AI Trust Gate）**：`{trust_label}`",
        "",
        "## 2. 字段结构与枚举画像",
        "| 字段名 | 数据类型 | 可为空 | 隐私敏感 | 自动识别枚举取值（Top） |",
        "| :--- | :--- | :---: | :---: | :--- |",
    ]

    for col in sorted(table.columns, key=lambda c: c.ordinal_position):
        sens = "🔒 是（禁止采集枚举）" if col.is_sensitive else "否"
        nullable = "是" if col.is_nullable else "否"
        prof = enum_by_col.get(col.column_name)
        if prof and prof.top_values_json:
            samples = ", ".join(
                f"`{v['value']}`({v['ratio']:.0%})" for v in prof.top_values_json[:5]
            )
        else:
            samples = "-"
        lines.append(
            f"| `{col.column_name}` | `{col.data_type}` | {nullable} | {sens} | {samples} |"
        )

    return "\n".join(lines)


class DataSpecGenerator:
    """Capability 3: AST-grounded data specification & dictionary generator with L2 feedback."""

    def __init__(self, llm_client: LLMClient, index_sync: IndexSyncService) -> None:
        self.llm_client = llm_client
        self.index_sync = index_sync

    async def generate_from_sql(
        self,
        session: AsyncSession,
        *,
        doc_key: str,
        title: str,
        sql: str,
        dialect: str = "duckdb",
    ) -> dict[str, Any]:
        ast_info = extract_sql_spec_ast(sql, dialect=dialect)
        markdown = _render_sql_spec_markdown(title, sql, ast_info)

        if self.llm_client.is_configured:
            try:
                business_note = await self.llm_client.chat_text(
                    "你是资深数仓治理专家，基于提供的精确 SQL AST 解析结果，补充一段简洁的"
                    "【业务解读与使用注意事项】（不超过120字），不要编造未出现的字段。",
                    json.dumps({"title": title, "ast": ast_info}, ensure_ascii=False),
                )
                markdown = f"{markdown}\n\n## 6. AI 业务解读与注意事项\n{business_note}\n"
            except Exception:  # noqa: BLE001
                pass

        stmt = select(MetricDocumentRecord).where(MetricDocumentRecord.doc_key == doc_key)
        existing = (await session.execute(stmt)).scalar_one_or_none()
        diff_md = ""

        if existing is None:
            rec = MetricDocumentRecord(
                doc_key=doc_key,
                title=title,
                doc_type="sql_spec",
                source_sql=sql,
                target_table=ast_info["source_tables"][0] if ast_info["source_tables"] else None,
                ast_summary_json=ast_info,
                markdown_content=markdown,
                previous_markdown=None,
                version=1,
                status="draft",
            )
            session.add(rec)
            await session.commit()
            await session.refresh(rec)
        else:
            diff_md = compute_markdown_diff(existing.markdown_content, markdown)
            existing.previous_markdown = existing.markdown_content
            existing.title = title
            existing.source_sql = sql
            existing.target_table = (
                ast_info["source_tables"][0] if ast_info["source_tables"] else None
            )
            existing.ast_summary_json = ast_info
            existing.markdown_content = markdown
            existing.version += 1
            existing.status = "draft"
            existing.updated_at = _utcnow()
            await session.commit()
            await session.refresh(existing)
            rec = existing

        return {
            "id": rec.id,
            "doc_key": rec.doc_key,
            "title": rec.title,
            "doc_type": rec.doc_type,
            "version": rec.version,
            "status": rec.status,
            "ast_summary": rec.ast_summary_json,
            "markdown_content": rec.markdown_content,
            "diff_from_previous": diff_md,
        }

    async def generate_from_table(
        self,
        session: AsyncSession,
        *,
        table_name: str,
    ) -> dict[str, Any]:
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
            raise KeyError(f"Table '{table_name}' not found in L1 metadata.")

        markdown = _render_table_dict_markdown(table)
        doc_key = f"table:{table.table_name}"
        ast_summary = {
            "table_name": table.table_name,
            "schema_name": table.schema_name,
            "row_count": table.row_count,
            "column_count": len(table.columns),
            "sensitive_columns": [c.column_name for c in table.columns if c.is_sensitive],
            "enum_profiled_columns": [p.column_name for p in table.enum_profiles],
        }

        existing = (
            await session.execute(
                select(MetricDocumentRecord).where(MetricDocumentRecord.doc_key == doc_key)
            )
        ).scalar_one_or_none()
        diff_md = ""

        if existing is None:
            rec = MetricDocumentRecord(
                doc_key=doc_key,
                title=f"数据表资产字典：{table.table_name}",
                doc_type="table_dict",
                source_sql=None,
                target_table=table.table_name,
                ast_summary_json=ast_summary,
                markdown_content=markdown,
                previous_markdown=None,
                version=1,
                status="draft",
            )
            session.add(rec)
            await session.commit()
            await session.refresh(rec)
        else:
            diff_md = compute_markdown_diff(existing.markdown_content, markdown)
            existing.previous_markdown = existing.markdown_content
            existing.ast_summary_json = ast_summary
            existing.markdown_content = markdown
            existing.version += 1
            existing.updated_at = _utcnow()
            await session.commit()
            await session.refresh(existing)
            rec = existing

        return {
            "id": rec.id,
            "doc_key": rec.doc_key,
            "title": rec.title,
            "doc_type": rec.doc_type,
            "version": rec.version,
            "status": rec.status,
            "ast_summary": rec.ast_summary_json,
            "markdown_content": rec.markdown_content,
            "diff_from_previous": diff_md,
        }

    async def certify_document(
        self,
        session: AsyncSession,
        *,
        doc_key: str,
        register_terms: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Certify a generated spec doc and feed approved terms back into L2 semantic index."""
        rec = (
            await session.execute(
                select(MetricDocumentRecord).where(MetricDocumentRecord.doc_key == doc_key)
            )
        ).scalar_one_or_none()
        if rec is None:
            raise KeyError(f"Metric document '{doc_key}' not found.")

        rec.status = "certified"
        rec.updated_at = _utcnow()
        await session.commit()

        registered: list[str] = []
        for item in register_terms or []:
            await self.index_sync.register_feedback_term(
                session,
                term=item["term"],
                target_model=item["target_model"],
                target_field=item["target_field"],
                canonical_value=item["canonical_value"],
            )
            registered.append(item["term"])

        return {
            "doc_key": rec.doc_key,
            "status": rec.status,
            "version": rec.version,
            "registered_terms": registered,
        }
