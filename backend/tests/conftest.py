"""Test setup. Runs before any `app` import, so the real .env is never loaded in tests.

Database tests run against in-memory SQLite by default (fast, no Docker).
To ALSO run the repository tests against Postgres, point TEST_DATABASE_URL at an
EMPTY, throwaway database (its tables are dropped and recreated). From the repo root:

    make db-test-create   # once: creates <POSTGRES_DB>_test
    make test-pg          # builds TEST_DATABASE_URL from the POSTGRES_* values in .env

Format: postgresql+asyncpg://<user>:<password>@localhost:<port>/<db>_test
"""

import os

os.environ["CONVOGPT_DISABLE_DOTENV"] = "1"
os.environ.setdefault("APP_ENV", "development")

from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.language_models import BaseChatModel
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.graph import build_agent
from app.api.deps import get_agent, get_repository
from app.db.models import Base
from app.db.repositories.blog_sql import SqlBlogRepository
from app.db.repositories.sql import SqlConversationRepository
from app.db.session import create_engine
from app.main import create_app

SQLITE_MEMORY = "sqlite+aiosqlite://"
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
BACKENDS = [SQLITE_MEMORY, *([TEST_DATABASE_URL] if TEST_DATABASE_URL else [])]


async def _fresh_engine(url: str) -> AsyncEngine:
    engine = create_engine(url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    return engine


async def _fresh_repository(url: str) -> SqlConversationRepository:
    return SqlConversationRepository(await _fresh_engine(url))


@pytest.fixture(params=BACKENDS, ids=lambda url: url.split(":")[0])
async def blog_repo(request: pytest.FixtureRequest) -> AsyncIterator[SqlBlogRepository]:
    """Blog repository on a fresh database, once per backend (SQLite, + Postgres if set)."""
    repository = SqlBlogRepository(await _fresh_engine(request.param))
    yield repository
    await repository.close()


@pytest.fixture
async def sqlite_blog_repo(tmp_path: Path) -> AsyncIterator[SqlBlogRepository]:
    """Blog repository on a SQLite *file* (API + runner tests).

    Not in-memory: that shares ONE connection between every session, and the background
    jobs' concurrent writes then deadlock on it. A file gives each session its own connection,
    like a real pool.
    """
    repository = SqlBlogRepository(await _fresh_engine(f"sqlite+aiosqlite:///{tmp_path}/blogs.db"))
    yield repository
    await repository.close()


@pytest.fixture(params=BACKENDS, ids=lambda url: url.split(":")[0])
async def repo(request: pytest.FixtureRequest) -> AsyncIterator[SqlConversationRepository]:
    """Runs the test once per database backend (SQLite, + Postgres if configured)."""
    repository = await _fresh_repository(request.param)
    yield repository
    await repository.close()


@pytest.fixture
async def sqlite_repo() -> AsyncIterator[SqlConversationRepository]:
    repository = await _fresh_repository(SQLITE_MEMORY)
    yield repository
    await repository.close()


ClientFactory = Callable[[BaseChatModel | None], AsyncClient]


@pytest.fixture
def make_client(sqlite_repo: SqlConversationRepository) -> ClientFactory:
    """Build an API client backed by SQLite and (optionally) a fake LLM.

    `app.dependency_overrides` swaps what `Depends(...)` returns, like jest.mock for DI.
    """

    def factory(model: BaseChatModel | None = None) -> AsyncClient:
        app = create_app()
        app.dependency_overrides[get_repository] = lambda: sqlite_repo
        if model is not None:
            agent = build_agent(model)
            app.dependency_overrides[get_agent] = lambda: agent
        else:
            app.state.agent = None
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    return factory
