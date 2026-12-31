from __future__ import annotations

import sqlglot
from sqlglot import exp


class SQLGuardError(ValueError):
    """Raised when a SQL statement violates read-only or syntax guardrails."""


FORBIDDEN_EXPRESSIONS = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.Command,
    exp.Copy,
    exp.Merge,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Grant,
    exp.Revoke,
)


def parse_and_validate_readonly(sql: str, dialect: str = "duckdb") -> exp.Expression:
    """Parse SQL via SQLGlot and enforce strict read-only SELECT semantics."""
    stripped = sql.strip().rstrip(";")
    if not stripped:
        raise SQLGuardError("SQL statement is empty.")

    try:
        statements = sqlglot.parse(stripped, read=dialect)
    except sqlglot.errors.ParseError as exc:
        raise SQLGuardError(f"SQL syntax error ({dialect}): {exc}") from exc

    if len(statements) != 1 or statements[0] is None:
        raise SQLGuardError("Only a single read-only SQL statement is permitted.")

    tree = statements[0]

    # Reject any forbidden DDL/DML nodes anywhere in the AST
    for node in tree.walk():
        if isinstance(node, FORBIDDEN_EXPRESSIONS):
            raise SQLGuardError(
                f"Forbidden non-read-only SQL operation detected: {type(node).__name__}"
            )

    if not isinstance(tree, (exp.Select, exp.Union)):
        raise SQLGuardError(
            f"Only SELECT/UNION queries are allowed; received {type(tree).__name__}."
        )

    return tree


def apply_pagination_and_transpile(
    sql: str,
    *,
    dialect: str = "duckdb",
    limit: int = 100,
    offset: int = 0,
    max_limit: int = 1000,
) -> str:
    """Validate read-only SQL, enforce safe LIMIT/OFFSET via AST, and render target dialect."""
    tree = parse_and_validate_readonly(sql, dialect=dialect)

    effective_limit = min(max(limit, 1), max_limit)
    existing_limit = tree.args.get("limit")
    if existing_limit is not None and isinstance(existing_limit.expression, exp.Literal):
        try:
            existing_val = int(existing_limit.expression.this)
            effective_limit = min(existing_val, max_limit, effective_limit)
        except ValueError:
            pass

    if isinstance(tree, (exp.Select, exp.Union)):
        tree = tree.limit(effective_limit)
        if offset > 0:
            tree = tree.offset(offset)

    return tree.sql(dialect=dialect)


def transpile_sql(sql: str, *, source_dialect: str, target_dialect: str) -> str:
    """Transpile a validated read-only SQL statement between dialects."""
    tree = parse_and_validate_readonly(sql, dialect=source_dialect)
    return tree.sql(dialect=target_dialect)
