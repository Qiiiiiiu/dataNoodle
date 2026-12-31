from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import sqlglot

from app.connectors.sql_guard import parse_and_validate_readonly
from app.metadata.semantic_schema import (
    QueryFilterSpec,
    SemanticMeasureSpec,
    SemanticModelSpec,
    SemanticQueryIntent,
)


class SemanticCompileError(ValueError):
    """Raised when a SemanticQueryIntent fails schema, security, or compile validation."""


@dataclass
class CompiledQuery:
    sql: str
    target_dialect: str
    tables_used: list[str] = field(default_factory=list)
    applied_rls: list[str] = field(default_factory=list)
    masked_columns: list[str] = field(default_factory=list)
    metrics_explained: list[dict[str, Any]] = field(default_factory=list)


def _format_sql_literal(value: Any, field_type: str = "string") -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value).replace("'", "''")
    if field_type == "date":
        return f"DATE '{text}'"
    return f"'{text}'"


def _extract_table_refs(expr_sql: str, known_tables: set[str]) -> set[str]:
    found: set[str] = set()
    for tbl in known_tables:
        if re.search(rf"\b{re.escape(tbl)}\.", expr_sql):
            found.add(tbl)
    return found


class SemanticCompiler:
    """Deterministic SQLGlot-backed compiler from SemanticQueryIntent -> safe target-dialect SQL."""

    def __init__(self, max_limit: int = 1000) -> None:
        self.max_limit = max_limit

    def _expand_measure_expr(
        self,
        measure: SemanticMeasureSpec,
        measures_by_name: dict[str, SemanticMeasureSpec],
        depth: int = 0,
    ) -> str:
        if depth > 5:
            raise SemanticCompileError(
                f"Circular derived measure dependency detected on '{measure.name}'."
            )

        if measure.type == "derived":
            expanded = measure.expr
            # Substitute referenced measure names longest-first to avoid partial replacement
            for ref_name in sorted(measures_by_name.keys(), key=len, reverse=True):
                if ref_name == measure.name:
                    continue
                if re.search(rf"\b{re.escape(ref_name)}\b", expanded):
                    sub_sql = self._expand_measure_expr(
                        measures_by_name[ref_name], measures_by_name, depth + 1
                    )
                    expanded = re.sub(
                        rf"\b{re.escape(ref_name)}\b", f"({sub_sql})", expanded
                    )
            return f"ROUND(({expanded}), 2)"

        condition = " AND ".join(f"({f})" for f in measure.filters)
        if measure.type == "sum":
            inner = (
                f"CASE WHEN {condition} THEN {measure.expr} ELSE 0 END"
                if condition
                else measure.expr
            )
            return f"ROUND(SUM({inner}), 2)"
        if measure.type == "count_distinct":
            inner = (
                f"CASE WHEN {condition} THEN {measure.expr} ELSE NULL END"
                if condition
                else measure.expr
            )
            return f"COUNT(DISTINCT {inner})"
        if measure.type == "count":
            inner = (
                f"CASE WHEN {condition} THEN 1 ELSE NULL END" if condition else measure.expr
            )
            return f"COUNT({inner})"
        if measure.type in ("avg", "min", "max"):
            inner = (
                f"CASE WHEN {condition} THEN {measure.expr} ELSE NULL END"
                if condition
                else measure.expr
            )
            fn = measure.type.upper()
            return f"ROUND({fn}({inner}), 2)"

        raise SemanticCompileError(f"Unsupported measure type '{measure.type}'.")

    def _build_filter_clause(
        self,
        flt: QueryFilterSpec,
        dims_by_name: dict[str, Any],
    ) -> str:
        if flt.field not in dims_by_name:
            raise SemanticCompileError(
                f"Unknown filter field '{flt.field}'. Allowed: {sorted(dims_by_name.keys())}"
            )
        dim = dims_by_name[flt.field]
        expr = dim.expr
        if flt.op == "BETWEEN":
            if not isinstance(flt.value, (list, tuple)) or len(flt.value) != 2:
                raise SemanticCompileError("BETWEEN filter requires a 2-element list [start, end].")
            v1 = _format_sql_literal(flt.value[0], dim.type)
            v2 = _format_sql_literal(flt.value[1], dim.type)
            return f"{expr} BETWEEN {v1} AND {v2}"
        if flt.op == "IN":
            if not isinstance(flt.value, (list, tuple)) or not flt.value:
                raise SemanticCompileError("IN filter requires a non-empty list.")
            vals = ", ".join(_format_sql_literal(v, dim.type) for v in flt.value)
            return f"{expr} IN ({vals})"
        lit = _format_sql_literal(flt.value, dim.type)
        return f"{expr} {flt.op} {lit}"

    def compile(
        self,
        model: SemanticModelSpec,
        intent: SemanticQueryIntent,
        *,
        user_role: str = "analyst",
        target_dialect: str = "duckdb",
    ) -> CompiledQuery:
        if intent.model != model.name:
            raise SemanticCompileError(
                f"Intent model '{intent.model}' does not match spec '{model.name}'."
            )

        dims_by_name = {d.name: d for d in model.dimensions}
        measures_by_name = {m.name: m for m in model.measures}
        joins_by_table = {j.target_table: j for j in model.joins}
        known_tables = {model.source.table, *joins_by_table.keys()}
        masking_by_col = {p.column: p for p in model.policies.column_masking}

        select_clauses: list[str] = []
        group_by_clauses: list[str] = []
        where_clauses: list[str] = []
        order_clauses: list[str] = []
        expr_bag: list[str] = []
        masked_columns: list[str] = []
        metrics_explained: list[dict[str, Any]] = []

        # Build SELECT + GROUP BY according to mode
        if intent.mode == "detail":
            if not intent.filters:
                raise SemanticCompileError(
                    "Detail queries require at least one filter (e.g., date range or region) "
                    "to prevent unrestricted full-table scans."
                )
            cols = (
                intent.detail_columns
                or model.detail_columns
                or [d.name for d in model.dimensions]
            )
            for col_name in cols:
                if col_name not in dims_by_name:
                    raise SemanticCompileError(
                        f"Unknown detail column '{col_name}'. Allowed: {sorted(dims_by_name)}"
                    )
                dim = dims_by_name[col_name]
                mask_policy = masking_by_col.get(col_name)
                if mask_policy and user_role not in mask_policy.roles_exempt:
                    expr = mask_policy.mask_expr
                    masked_columns.append(col_name)
                else:
                    expr = dim.expr
                select_clauses.append(f"{expr} AS {col_name}")
                expr_bag.append(expr)
        else:
            if not intent.metrics:
                raise SemanticCompileError("Semantic query requires at least one metric.")
            for dim_name in intent.dimensions:
                if dim_name not in dims_by_name:
                    raise SemanticCompileError(
                        f"Unknown dimension '{dim_name}'. Allowed: {sorted(dims_by_name)}"
                    )
                dim = dims_by_name[dim_name]
                mask_policy = masking_by_col.get(dim_name)
                if mask_policy and user_role not in mask_policy.roles_exempt:
                    expr = mask_policy.mask_expr
                    masked_columns.append(dim_name)
                else:
                    expr = dim.expr
                select_clauses.append(f"{expr} AS {dim_name}")
                group_by_clauses.append(expr)
                expr_bag.append(expr)

            for m_name in intent.metrics:
                if m_name not in measures_by_name:
                    raise SemanticCompileError(
                        f"Unknown metric '{m_name}'. Allowed: {sorted(measures_by_name)}"
                    )
                measure = measures_by_name[m_name]
                m_sql = self._expand_measure_expr(measure, measures_by_name)
                select_clauses.append(f"{m_sql} AS {m_name}")
                expr_bag.append(m_sql)
                metrics_explained.append(
                    {
                        "name": measure.name,
                        "label": measure.label or measure.name,
                        "type": measure.type,
                        "expr": measure.expr,
                        "filters": measure.filters,
                        "description": measure.description,
                    }
                )

        # Build WHERE filters
        for flt in intent.filters:
            clause = self._build_filter_clause(flt, dims_by_name)
            where_clauses.append(clause)
            expr_bag.append(clause)

        # Enforce mandatory RLS policies
        applied_rls: list[str] = []
        for rls in model.policies.row_level_security:
            if rls.role == user_role:
                where_clauses.append(f"({rls.condition})")
                expr_bag.append(rls.condition)
                applied_rls.append(rls.condition)

        # Build ORDER BY
        allowed_order_fields = set(dims_by_name.keys()) | set(measures_by_name.keys())
        for ob in intent.order_by:
            if ob.field not in allowed_order_fields:
                raise SemanticCompileError(f"Unknown order_by field '{ob.field}'.")
            order_clauses.append(f"{ob.field} {ob.direction}")

        # Resolve minimal JOIN set
        needed_tables: set[str] = set()
        for snippet in expr_bag:
            needed_tables |= _extract_table_refs(snippet, known_tables)
        needed_tables.discard(model.source.table)

        join_clauses: list[str] = []
        ordered_used_tables: list[str] = [model.source.table]
        for join in model.joins:
            if join.target_table in needed_tables:
                join_clauses.append(f"{join.join_type} JOIN {join.target_table} ON {join.on}")
                ordered_used_tables.append(join.target_table)

        # Assemble canonical SQL
        sql_parts = [
            f"SELECT {', '.join(select_clauses)}",
            f"FROM {model.source.table}",
        ]
        if join_clauses:
            sql_parts.extend(join_clauses)
        if where_clauses:
            sql_parts.append(f"WHERE {' AND '.join(where_clauses)}")
        if group_by_clauses:
            sql_parts.append(f"GROUP BY {', '.join(group_by_clauses)}")
        if order_clauses:
            sql_parts.append(f"ORDER BY {', '.join(order_clauses)}")

        effective_limit = min(max(intent.limit, 1), self.max_limit)
        sql_parts.append(f"LIMIT {effective_limit}")
        if intent.offset > 0:
            sql_parts.append(f"OFFSET {intent.offset}")

        raw_sql = "\n".join(sql_parts)

        # Transpile via SQLGlot and run final read-only AST verification
        parsed = parse_and_validate_readonly(raw_sql, dialect="duckdb")
        final_sql = sqlglot.transpile(
            parsed.sql(dialect="duckdb"),
            read="duckdb",
            write=target_dialect,
            pretty=True,
        )[0]

        return CompiledQuery(
            sql=final_sql,
            target_dialect=target_dialect,
            tables_used=ordered_used_tables,
            applied_rls=applied_rls,
            masked_columns=masked_columns,
            metrics_explained=metrics_explained,
        )
