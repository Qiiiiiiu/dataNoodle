from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class QueryJobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class PhysicalTableInfo(BaseModel):
    schema_name: str
    table_name: str
    table_type: str = "BASE TABLE"
    row_count: int = 0
    time_column: str | None = None
    primary_key_column: str | None = None
    latest_data_at: datetime | None = None


class PhysicalColumnInfo(BaseModel):
    column_name: str
    data_type: str
    is_nullable: bool = True
    ordinal_position: int = 0


class ExplainResult(BaseModel):
    valid: bool
    dialect: str
    plan_text: str = ""
    error: str | None = None


class QueryJob(BaseModel):
    job_id: str
    status: QueryJobStatus
    sql: str
    dialect: str
    created_at: datetime
    completed_at: datetime | None = None
    error: str | None = None


class QueryResult(BaseModel):
    job_id: str
    sql: str
    dialect: str
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    elapsed_ms: float = 0.0
    truncated: bool = False


class BaseDataConnector(ABC):
    """Cloud-ready async data connector contract.

    Designed around real cloud engines (Athena / Doris / MaxCompute) with
    async submit/poll/fetch, pagination, timeout/cancellation, and explicit SQLGlot dialect.
    """

    connector_type: str
    dialect: str

    @abstractmethod
    async def health_check(self) -> dict[str, Any]:
        """Verify upstream connectivity and return status metadata."""

    @abstractmethod
    async def list_tables(self) -> list[PhysicalTableInfo]:
        """Discover physical tables read-only from upstream catalog/system tables."""

    @abstractmethod
    async def get_table_columns(
        self, schema_name: str, table_name: str
    ) -> list[PhysicalColumnInfo]:
        """Fetch ordered physical columns for a specific table."""

    @abstractmethod
    async def explain_sql(self, sql: str) -> ExplainResult:
        """Dry-run validate a read-only SQL statement without returning full results."""

    @abstractmethod
    async def submit_query(
        self,
        sql: str,
        *,
        limit: int = 100,
        offset: int = 0,
        timeout_seconds: float = 30.0,
    ) -> QueryJob:
        """Submit an asynchronous read-only query job."""

    @abstractmethod
    async def get_query_status(self, job_id: str) -> QueryJob:
        """Poll the current status of a submitted query job."""

    @abstractmethod
    async def fetch_query_results(self, job_id: str) -> QueryResult:
        """Fetch results of a completed query job."""

    @abstractmethod
    async def cancel_query(self, job_id: str) -> bool:
        """Attempt to cancel an in-flight query job."""

    async def execute_query(
        self,
        sql: str,
        *,
        limit: int = 100,
        offset: int = 0,
        timeout_seconds: float = 30.0,
    ) -> QueryResult:
        """Submit, await completion, and fetch results for a read-only SQL query."""
        job = await self.submit_query(
            sql, limit=limit, offset=offset, timeout_seconds=timeout_seconds
        )
        if job.status == QueryJobStatus.FAILED:
            raise RuntimeError(job.error or f"Query {job.job_id} failed")
        if job.status == QueryJobStatus.CANCELLED:
            raise TimeoutError(job.error or f"Query {job.job_id} was cancelled or timed out")
        return await self.fetch_query_results(job.job_id)
