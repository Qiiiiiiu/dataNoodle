from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base declarative class for all platform metadata ORM models."""


def _ensure_sqlite_parent_dir(db_url: str) -> None:
    prefix = "sqlite+aiosqlite:///"
    if db_url.startswith(prefix):
        raw_path = db_url[len(prefix) :]
        if raw_path and raw_path != ":memory:":
            Path(raw_path).parent.mkdir(parents=True, exist_ok=True)


def create_engine_from_url(db_url: str, echo: bool = False) -> AsyncEngine:
    """Create an async SQLAlchemy engine portable across SQLite (WAL) and PostgreSQL."""
    _ensure_sqlite_parent_dir(db_url)
    is_sqlite = db_url.startswith("sqlite")

    engine_kwargs: dict[str, Any] = {"echo": echo, "future": True}
    if is_sqlite:
        engine_kwargs["connect_args"] = {"check_same_thread": False}
    else:
        engine_kwargs["pool_pre_ping"] = True

    engine = create_async_engine(db_url, **engine_kwargs)

    if is_sqlite:

        @event.listens_for(engine.sync_engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.execute("PRAGMA busy_timeout=5000;")
            cursor.close()

    return engine


class DatabaseManager:
    """Manages engine and async session lifecycle, cleanly overridable in tests."""

    def __init__(self, db_url: str, echo: bool = False) -> None:
        self.db_url = db_url
        self.engine = create_engine_from_url(db_url, echo=echo)
        self.session_factory = async_sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )

    async def init_models(self) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def check_health(self) -> dict[str, Any]:
        is_sqlite = self.db_url.startswith("sqlite")
        async with self.session_factory() as session:
            await session.execute(text("SELECT 1"))
            journal_mode: str | None = None
            if is_sqlite:
                res = await session.execute(text("PRAGMA journal_mode;"))
                journal_mode = str(res.scalar_one())
        return {
            "dialect": "sqlite" if is_sqlite else "postgresql",
            "connected": True,
            "journal_mode": journal_mode,
        }

    async def close(self) -> None:
        await self.engine.dispose()

    async def get_session(self) -> AsyncGenerator[AsyncSession, None]:
        async with self.session_factory() as session:
            yield session
