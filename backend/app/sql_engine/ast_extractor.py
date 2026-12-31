from __future__ import annotations

import difflib
from typing import Any

from sqlglot import exp

from app.connectors.sql_guard import parse_and_validate_readonly

EXCLUSION_NODES = (exp.NEQ, exp.Not)


def extract_sql_spec_ast(sql: str, dialect: str = "duckdb") -> dict[str, Any]:
    """Deterministically extract lineage, joins, filters, granularity, and metrics via SQLGlot."""
    tree = parse_and_validate_readonly(sql, dialect=dialect)

    # Identify CTE names so they are distinguished from physical base tables
    cte_names: list[str] = []
    for cte in tree.find_all(exp.CTE):
        alias = cte.alias_or_name
        if alias and alias not in cte_names:
            cte_names.append(alias)
    cte_set = {c.lower() for c in cte_names}

    # Physical source tables
    source_tables: list[str] = []
    for tbl in tree.find_all(exp.Table):
        name = tbl.name
        if not name or name.lower() in cte_set:
            continue
        fq = f"{tbl.db}.{name}" if tbl.db else name
        if fq not in source_tables:
            source_tables.append(fq)

    # Joins
    joins: list[dict[str, str]] = []
    for j in tree.find_all(exp.Join):
        target = j.this.sql(dialect=dialect) if j.this else ""
        on_expr = j.args.get("on")
        join_side = (j.side or "INNER").upper()
        joins.append(
            {
                "join_type": join_side,
                "target": target,
                "on": on_expr.sql(dialect=dialect) if on_expr else "",
            }
        )

    # WHERE & HAVING filters (flagging explicit exclusion rules)
    filters: list[dict[str, Any]] = []
    for where in tree.find_all(exp.Where):
        predicates = _split_and_predicates(where.this)
        for pred in predicates:
            pred_sql = pred.sql(dialect=dialect)
            is_exclusion = _looks_like_exclusion(pred, pred_sql)
            filters.append({"scope": "WHERE", "expression": pred_sql, "is_exclusion": is_exclusion})

    for having in tree.find_all(exp.Having):
        for pred in _split_and_predicates(having.this):
            pred_sql = pred.sql(dialect=dialect)
            filters.append(
                {
                    "scope": "HAVING",
                    "expression": pred_sql,
                    "is_exclusion": _looks_like_exclusion(pred, pred_sql),
                }
            )

    # Outer SELECT granularity & output columns
    outer_select = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
    group_by_cols: list[str] = []
    output_columns: list[dict[str, Any]] = []

    if outer_select is not None:
        gb = outer_select.args.get("group")
        if gb is not None:
            group_by_cols = [e.sql(dialect=dialect) for e in gb.expressions]

        for proj in outer_select.expressions:
            alias = proj.alias_or_name or proj.sql(dialect=dialect)
            raw_expr = proj.this if isinstance(proj, exp.Alias) else proj
            agg_nodes = list(raw_expr.find_all(exp.AggFunc))
            agg_names = sorted({type(a).__name__.upper() for a in agg_nodes})
            ref_cols = sorted(
                {
                    f"{c.table}.{c.name}" if c.table else c.name
                    for c in raw_expr.find_all(exp.Column)
                }
            )
            output_columns.append(
                {
                    "name": alias,
                    "expression": raw_expr.sql(dialect=dialect),
                    "is_metric": bool(agg_nodes),
                    "aggregations": agg_names,
                    "referenced_columns": ref_cols,
                }
            )

    return {
        "dialect": dialect,
        "ctes": cte_names,
        "source_tables": source_tables,
        "joins": joins,
        "filters": filters,
        "group_by": group_by_cols,
        "output_columns": output_columns,
    }


def _split_and_predicates(node: exp.Expression | None) -> list[exp.Expression]:
    if node is None:
        return []
    if isinstance(node, exp.And):
        return _split_and_predicates(node.this) + _split_and_predicates(node.expression)
    if isinstance(node, exp.Paren):
        return _split_and_predicates(node.this)
    return [node]


def _looks_like_exclusion(node: exp.Expression, sql_text: str) -> bool:
    upper = sql_text.upper()
    if any(isinstance(n, EXCLUSION_NODES) for n in node.walk()):
        return True
    return any(kw in upper for kw in ("= FALSE", "NOT IN", "!=", "<>", "IS NOT NULL"))


def compute_markdown_diff(old_md: str | None, new_md: str) -> str:
    """Produce a readable unified diff between previous and current specification versions."""
    if not old_md:
        return ""
    diff_lines = difflib.unified_diff(
        old_md.splitlines(),
        new_md.splitlines(),
        fromfile="previous_version.md",
        tofile="current_version.md",
        lineterm="",
    )
    return "\n".join(diff_lines)
