from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class DataSourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    connector_type: str
    dialect: str
    is_active: bool
    created_at: datetime


class ColumnMetaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    column_name: str
    data_type: str
    is_nullable: bool
    ordinal_position: int
    is_sensitive: bool
    description: str | None = None


class EnumProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    column_name: str
    distinct_count: int
    top_values_json: list[dict[str, Any]]
    profiled_at: datetime


class TrustStateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: str
    summary: str
    blocking_reasons_json: list[dict[str, Any]]
    warning_reasons_json: list[dict[str, Any]]
    executed_sql_count: int
    last_checked_at: datetime


class TableMetaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    schema_name: str
    table_name: str
    table_type: str
    row_count: int
    time_column: str | None
    primary_key_column: str | None
    latest_data_at: datetime | None
    last_synced_at: datetime
    columns: list[ColumnMetaOut] = []
    enum_profiles: list[EnumProfileOut] = []
    trust_state: TrustStateOut | None = None


class QualityRunRequest(BaseModel):
    table_name: str | None = None


class TrustGateResponse(BaseModel):
    table_name: str
    status: str
    ai_allowed: bool
    requires_warning: bool
    summary: str
    latest_data_at: datetime | None
    blocking_reasons: list[dict[str, Any]]
    warning_reasons: list[dict[str, Any]]
    executed_sql_count: int
    last_checked_at: datetime | None


# --- Phase 2 Schemas ---


class SemanticFieldOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    field_type: str
    name: str
    label: str
    data_type: str
    expr: str
    filters_json: list[str]
    synonyms_json: list[str]
    description: str
    is_certified: bool


class SemanticModelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    source_schema: str
    source_table: str
    description: str
    status: str
    broken_reason: str | None
    updated_at: datetime
    fields: list[SemanticFieldOut] = []


class FeedbackTermRequest(BaseModel):
    term: str
    target_model: str
    target_field: str
    canonical_value: str


class ChatAskRequest(BaseModel):
    question: str = Field(..., min_length=1)
    session_id: str = "default"
    user_role: str = "analyst"


class ChatFeedbackRequest(BaseModel):
    audit_log_id: int
    feedback: Literal["up", "down"]
    note: str | None = None
    register_term: FeedbackTermRequest | None = None


class GenerateSqlDocRequest(BaseModel):
    doc_key: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    sql: str = Field(..., min_length=1)
    dialect: str = "duckdb"


class CertifyDocRequest(BaseModel):
    register_terms: list[FeedbackTermRequest] = Field(default_factory=list)


class MetricDocSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    doc_key: str
    title: str
    doc_type: str
    target_table: str | None
    version: int
    status: str
    updated_at: datetime


class MetricDocDetailOut(MetricDocSummaryOut):
    source_sql: str | None
    ast_summary_json: dict[str, Any]
    markdown_content: str
    previous_markdown: str | None


# --- Phase 3 Schemas: Req-to-SQL Copilot (Cap 2) ---


class SqlCopilotRequest(BaseModel):
    requirement: str = Field(..., min_length=1)
    target_dialect: Literal["duckdb", "doris", "trino"] = "duckdb"
    clarifications: dict[str, str] = Field(default_factory=dict)
    use_defaults: bool = False
