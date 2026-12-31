from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
REPO_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "dataNoodle"
    app_env: str = "development"
    app_debug: bool = True
    app_host: str = "0.0.0.0"
    app_port: int = 8000

    # Local dev default: SQLite WAL. Production: postgresql+asyncpg://...
    app_db_url: str = f"sqlite+aiosqlite:///{(REPO_ROOT / 'data' / 'noodle_app.db').as_posix()}"
    demo_duckdb_path: str = str((REPO_ROOT / "data" / "demo_lakehouse.duckdb").resolve())
    semantic_models_dir: str = str((REPO_ROOT / "semantic_models").resolve())

    # Quality & Guardrail settings
    quality_default_freshness_sla_hours: int = 24
    quality_enum_max_cardinality: int = 100
    quality_enum_top_n: int = 50
    quality_lookback_days: int = 30
    query_default_limit: int = 100
    query_max_limit: int = 1000
    query_default_timeout_seconds: int = 30
    cache_ttl_seconds: int = 300

    # LLM & Embedding (OpenAI-compatible; empty key uses deterministic local fallback)
    llm_api_base: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    embedding_model: str = "text-embedding-3-small"

    def resolved_semantic_dir(self) -> Path:
        path = Path(self.semantic_models_dir)
        if not path.is_absolute():
            return (BACKEND_DIR / path).resolve()
        return path

    def resolved_db_url(self) -> str:
        """Resolve relative SQLite paths against backend dir for consistent CLI/runtime."""
        url = self.app_db_url
        prefix = "sqlite+aiosqlite:///"
        if url.startswith(prefix):
            raw_path = url[len(prefix) :]
            if raw_path != ":memory:" and not Path(raw_path).is_absolute():
                resolved = (BACKEND_DIR / raw_path).resolve()
                return f"{prefix}{resolved.as_posix()}"
        return url

    def resolved_duckdb_path(self) -> Path:
        path = Path(self.demo_duckdb_path)
        if not path.is_absolute():
            return (BACKEND_DIR / path).resolve()
        return path


@lru_cache
def get_settings() -> Settings:
    return Settings()
