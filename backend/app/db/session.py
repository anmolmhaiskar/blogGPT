"""Async SQLAlchemy engine + session factory.

The DATABASE_URL prefix picks the database and driver:
    postgresql+asyncpg://...   sqlite+aiosqlite://...   mysql+aiomysql://...
Database-specific engine options live ONLY in this file.
"""

from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool


def create_engine(database_url: str) -> AsyncEngine:
    if database_url.startswith("sqlite"):
        return _create_sqlite_engine(database_url)
    return create_async_engine(database_url, pool_pre_ping=True)


def _create_sqlite_engine(database_url: str) -> AsyncEngine:
    in_memory = database_url in ("sqlite+aiosqlite://", "sqlite+aiosqlite:///:memory:")
    kwargs: dict[str, Any] = {}
    if in_memory:
        kwargs = {"poolclass": StaticPool, "connect_args": {"check_same_thread": False}}
    engine = create_async_engine(database_url, **kwargs)

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
