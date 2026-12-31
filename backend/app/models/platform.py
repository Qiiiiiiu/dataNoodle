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


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class DataSource(Base):
    """Registered upstream data source (local DuckDB mock or cloud Lakehouse)."""

    __tablename__ = "data_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    connector_type: Mapped[str] = mapped_column(String(64), nullable=False)
    dialect: Mapped[str] = mapped_column(String(32), nullable=False)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    tables: Mapped[list[TableMeta]] = relationship(
        "TableMeta", back_populates="data_source", cascade="all, delete-orphan"
    )


class TableMeta(Base):
    """L1 physical table metadata synchronized read-only from upstream."""

    __tablename__ = "table_metas"
    __table_args__ = (
        UniqueConstraint("data_source_id", "schema_name", "table_name", name="uq_table_identity"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    data_source_id: Mapped[int] = mapped_column(
        ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    schema_name: Mapped[str] = mapped_column(String(128), nullable=False, default="main")
    table_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    table_type: Mapped[str] = mapped_column(String(32), nullable=False, default="BASE TABLE")
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    time_column: Mapped[str | None] = mapped_column(String(128), nullable=True)
    primary_key_column: Mapped[str | None] = mapped_column(String(128), nullable=True)
    latest_data_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_synced_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    data_source: Mapped[DataSource] = relationship("DataSource", back_populates="tables")
    columns: Mapped[list[ColumnMeta]] = relationship(
        "ColumnMeta", back_populates="table", cascade="all, delete-orphan"
    )
    enum_profiles: Mapped[list[ColumnEnumProfile]] = relationship(
        "ColumnEnumProfile", back_populates="table", cascade="all, delete-orphan"
    )
    quality_rules: Mapped[list[QualityRule]] = relationship(
        "QualityRule", back_populates="table", cascade="all, delete-orphan"
    )
    trust_state: Mapped[TableTrustState | None] = relationship(
        "TableTrustState", back_populates="table", uselist=False, cascade="all, delete-orphan"
    )


class ColumnMeta(Base):
    """L1 physical column metadata."""

    __tablename__ = "column_metas"
    __table_args__ = (UniqueConstraint("table_id", "column_name", name="uq_table_column"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    table_id: Mapped[int] = mapped_column(
        ForeignKey("table_metas.id", ondelete="CASCADE"), nullable=False, index=True
    )
    column_name: Mapped[str] = mapped_column(String(128), nullable=False)
    data_type: Mapped[str] = mapped_column(String(64), nullable=False)
    is_nullable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    ordinal_position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_sensitive: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    table: Mapped[TableMeta] = relationship("TableMeta", back_populates="columns")


class ColumnEnumProfile(Base):
    """L2/L3 auto-profiled real enum values for low-cardinality, non-sensitive columns."""

    __tablename__ = "column_enum_profiles"
    __table_args__ = (UniqueConstraint("table_id", "column_name", name="uq_table_enum_column"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    table_id: Mapped[int] = mapped_column(
        ForeignKey("table_metas.id", ondelete="CASCADE"), nullable=False, index=True
    )
    column_name: Mapped[str] = mapped_column(String(128), nullable=False)
    distinct_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    top_values_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    profiled_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    table: Mapped[TableMeta] = relationship("TableMeta", back_populates="enum_profiles")


class QualityRule(Base):
    """L3 configurable data quality rule for push-down profiling."""

    __tablename__ = "quality_rules"
    __table_args__ = (
        UniqueConstraint("table_id", "rule_name", name="uq_table_quality_rule_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    table_id: Mapped[int] = mapped_column(
        ForeignKey("table_metas.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rule_name: Mapped[str] = mapped_column(String(128), nullable=False)
    rule_type: Mapped[str] = mapped_column(
        String(64), nullable=False
    )  # freshness_sla | pk_unique | null_rate | non_negative | row_count_min
    column_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="warning")
    params_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    table: Mapped[TableMeta] = relationship("TableMeta", back_populates="quality_rules")


class QualityCheckRun(Base):
    """L3 historical record of a single quality check execution."""

    __tablename__ = "quality_check_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    table_id: Mapped[int] = mapped_column(
        ForeignKey("table_metas.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rule_name: Mapped[str] = mapped_column(String(128), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    metric_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    executed_sql: Mapped[str] = mapped_column(Text, nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class TableTrustState(Base):
    """L3 aggregated AI Trust Gate state (healthy | warning | blocked) per table."""

    __tablename__ = "table_trust_states"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    table_id: Mapped[int] = mapped_column(
        ForeignKey("table_metas.id", ondelete="CASCADE"), unique=True, nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="healthy"
    )  # healthy | warning | blocked
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="No checks run yet")
    blocking_reasons_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    warning_reasons_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    executed_sql_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_checked_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    table: Mapped[TableMeta] = relationship("TableMeta", back_populates="trust_state")
