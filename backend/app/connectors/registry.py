from __future__ import annotations

from typing import Any

from app.connectors.base import BaseDataConnector
from app.connectors.duckdb_mock import DuckDBMockConnector


def build_connector(
    connector_type: str,
    config: dict[str, Any],
    *,
    max_limit: int = 1000,
) -> BaseDataConnector:
    """Factory resolving connector_type to a concrete BaseDataConnector instance."""
    if connector_type == "duckdb_mock":
        db_path = config.get("db_path")
        if not db_path:
            raise ValueError("duckdb_mock connector requires 'db_path' in config_json")
        return DuckDBMockConnector(db_path=db_path, max_limit=max_limit)

    raise ValueError(
        f"Unsupported connector_type '{connector_type}'. "
        "Currently installed adapters: ['duckdb_mock']. "
        "Cloud adapters (doris, athena, maxcompute) plug into this registry."
    )
