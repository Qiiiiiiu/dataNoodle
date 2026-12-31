from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class SemanticSourceSpec(BaseModel):
    schema_name: str = Field(default="main", alias="schema")
    table: str

    model_config = {"populate_by_name": True}


class SemanticJoinSpec(BaseModel):
    name: str
    target_table: str
    relationship: str = "many_to_one"
    join_type: Literal["LEFT", "INNER"] = "LEFT"
    on: str

    @model_validator(mode="before")
    @classmethod
    def _normalize_yaml_on_key(cls, data: Any) -> Any:
        # PyYAML parses unquoted YAML 1.1 key `on:` as boolean True
        if isinstance(data, dict) and "on" not in data:
            normalized = dict(data)
            if True in normalized:
                normalized["on"] = normalized.pop(True)
            elif "join_on" in normalized:
                normalized["on"] = normalized.pop("join_on")
            return normalized
        return data


class SemanticDimensionSpec(BaseModel):
    name: str
    label: str = ""
    type: str = "string"
    expr: str
    granularities: list[str] = Field(default_factory=list)
    synonyms: list[str] = Field(default_factory=list)
    description: str = ""


class SemanticMeasureSpec(BaseModel):
    name: str
    label: str = ""
    type: Literal["sum", "count", "count_distinct", "avg", "min", "max", "derived"]
    expr: str
    filters: list[str] = Field(default_factory=list)
    format: str | None = None
    synonyms: list[str] = Field(default_factory=list)
    description: str = ""


class RowLevelPolicySpec(BaseModel):
    role: str
    condition: str


class ColumnMaskingPolicySpec(BaseModel):
    column: str
    roles_exempt: list[str] = Field(default_factory=list)
    mask_expr: str


class SemanticPoliciesSpec(BaseModel):
    row_level_security: list[RowLevelPolicySpec] = Field(default_factory=list)
    column_masking: list[ColumnMaskingPolicySpec] = Field(default_factory=list)


class SemanticModelSpec(BaseModel):
    name: str
    description: str = ""
    source: SemanticSourceSpec
    primary_key: str | None = None
    default_time_dimension: str | None = None
    detail_columns: list[str] = Field(default_factory=list)
    joins: list[SemanticJoinSpec] = Field(default_factory=list)
    dimensions: list[SemanticDimensionSpec] = Field(default_factory=list)
    measures: list[SemanticMeasureSpec] = Field(default_factory=list)
    policies: SemanticPoliciesSpec = Field(default_factory=SemanticPoliciesSpec)


class SemanticModelFile(BaseModel):
    version: str = "1.0"
    model: SemanticModelSpec


class GlossaryTermSpec(BaseModel):
    term: str
    target_model: str
    target_field: str
    canonical_value: str


class GlossaryFileSpec(BaseModel):
    version: str = "1.0"
    terms: list[GlossaryTermSpec] = Field(default_factory=list)


class QueryFilterSpec(BaseModel):
    field: str
    op: Literal["=", "!=", ">", ">=", "<", "<=", "IN", "BETWEEN"]
    value: Any


class QueryOrderSpec(BaseModel):
    field: str
    direction: Literal["ASC", "DESC"] = "DESC"


class SemanticQueryIntent(BaseModel):
    """Strict structured query contract output by LLM and validated before SQLGlot compile."""

    mode: Literal["semantic", "detail", "explore_sql"] = "semantic"
    model: str
    metrics: list[str] = Field(default_factory=list)
    dimensions: list[str] = Field(default_factory=list)
    detail_columns: list[str] = Field(default_factory=list)
    filters: list[QueryFilterSpec] = Field(default_factory=list)
    order_by: list[QueryOrderSpec] = Field(default_factory=list)
    limit: int = Field(default=100, ge=1, le=1000)
    offset: int = Field(default=0, ge=0)
    explore_sql: str | None = None
