from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class SemanticModelRecord(Base):
    """L2 declarative semantic business model persisted in the platform DB."""

    __tablename__ = "semantic_models"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    source_schema: Mapped[str] = mapped_column(String(128), nullable=False, default="main")
    source_table: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    spec_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="certified"
    )  # certified | draft | schema_broken
    broken_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )

    fields: Mapped[list[SemanticFieldRecord]] = relationship(
        "SemanticFieldRecord", back_populates="model", cascade="all, delete-orphan"
    )


class SemanticFieldRecord(Base):
    """Expanded L2 semantic metrics and dimensions for fine-grained search & governance."""

    __tablename__ = "semantic_fields"
    __table_args__ = (
        UniqueConstraint("model_id", "field_type", "name", name="uq_semantic_model_field"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model_id: Mapped[int] = mapped_column(
        ForeignKey("semantic_models.id", ondelete="CASCADE"), nullable=False, index=True
    )
    field_type: Mapped[str] = mapped_column(String(32), nullable=False)  # metric | dimension
    name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    data_type: Mapped[str] = mapped_column(String(32), nullable=False, default="string")
    expr: Mapped[str] = mapped_column(Text, nullable=False)
    filters_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    synonyms_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_certified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    model: Mapped[SemanticModelRecord] = relationship(
        "SemanticModelRecord", back_populates="fields"
    )


class TermDictionaryRecord(Base):
    """Flattened lexical dictionary powering Path-1 exact/synonym/enum matching."""

    __tablename__ = "term_dictionary"
    __table_args__ = (
        UniqueConstraint(
            "normalized_term",
            "source",
            "target_model",
            "target_field",
            "canonical_value",
            name="uq_term_entry",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    term: Mapped[str] = mapped_column(String(256), nullable=False)
    normalized_term: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    source: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # yaml_synonym | glossary | auto_enum | user_feedback
    target_model: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    target_field: Mapped[str] = mapped_column(String(128), nullable=False)
    canonical_value: Mapped[str] = mapped_column(String(256), nullable=False)
    weight: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)


class AssetEmbeddingRecord(Base):
    """Dense vector embeddings powering Path-2 semantic recall (hash-diffed to save cost)."""

    __tablename__ = "asset_embeddings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asset_key: Mapped[str] = mapped_column(String(256), unique=True, nullable=False, index=True)
    asset_type: Mapped[str] = mapped_column(String(32), nullable=False)  # metric|dimension|model
    model_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    field_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    search_text: Mapped[str] = mapped_column(Text, nullable=False)
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_json: Mapped[list[float]] = mapped_column(JSON, nullable=False, default=list)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )


class MetricDocumentRecord(Base):
    """Capability 3: Auto-generated data specification & metric dictionary documents."""

    __tablename__ = "metric_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    doc_key: Mapped[str] = mapped_column(String(256), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    doc_type: Mapped[str] = mapped_column(String(32), nullable=False)  # sql_spec | table_dict
    source_sql: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_table: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ast_summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    markdown_content: Mapped[str] = mapped_column(Text, nullable=False)
    previous_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="draft"
    )  # draft | certified
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )


class QueryAuditLogRecord(Base):
    """L4 audit & feedback log for Chat-to-BI queries (feeds the Golden SQL flywheel)."""

    __tablename__ = "query_audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    user_role: Mapped[str] = mapped_column(String(64), nullable=False, default="analyst")
    question: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # semantic | detail | explore_sql | blocked
    trust_status: Mapped[str] = mapped_column(String(16), nullable=False, default="healthy")
    intent_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    compiled_sql: Mapped[str | None] = mapped_column(Text, nullable=True)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    elapsed_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cache_hit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    feedback: Mapped[str | None] = mapped_column(String(16), nullable=True)  # up | down
    feedback_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
