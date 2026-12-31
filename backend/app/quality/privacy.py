from __future__ import annotations

import re

# Columns matching these patterns are treated as PII/sensitive and never sampled into enum profiles.
PII_PATTERNS = (
    re.compile(r"(phone|mobile|tel|cell)", re.IGNORECASE),
    re.compile(r"(email|mail)", re.IGNORECASE),
    re.compile(r"(id_card|identity|ssn|passport|license)", re.IGNORECASE),
    re.compile(r"(password|passwd|secret|token|api_key)", re.IGNORECASE),
    re.compile(r"(address|street|bank|card_no|account_no)", re.IGNORECASE),
)

# High-cardinality identifier/code patterns excluded from enum profiling even if VARCHAR.
IDENTIFIER_PATTERNS = (
    re.compile(r"(^id$|_id$)", re.IGNORECASE),
    re.compile(r"(uuid|guid|trace_id|request_id|session_id)", re.IGNORECASE),
    re.compile(r"(sku_code|order_no|serial_no|barcode)", re.IGNORECASE),
)

STRING_TYPE_KEYWORDS = ("VARCHAR", "CHAR", "TEXT", "STRING")


def is_sensitive_column(column_name: str) -> bool:
    """Return True if column name indicates PII or sensitive data."""
    return any(p.search(column_name) for p in PII_PATTERNS)


def is_identifier_column(column_name: str) -> bool:
    """Return True if column name looks like a high-cardinality identifier."""
    return any(p.search(column_name) for p in IDENTIFIER_PATTERNS)


def is_enum_profile_candidate(column_name: str, data_type: str) -> bool:
    """Determine if a column is safe and eligible for low-cardinality enum profiling."""
    upper_type = data_type.upper()
    if not any(kw in upper_type for kw in STRING_TYPE_KEYWORDS):
        return False
    if is_sensitive_column(column_name):
        return False
    return not is_identifier_column(column_name)
