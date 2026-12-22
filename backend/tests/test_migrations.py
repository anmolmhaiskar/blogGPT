"""The hand-written migrations must create exactly what the models describe."""

import importlib.util
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from app.db.models import Base

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def _load(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MIGRATIONS = [_load(path) for path in sorted(VERSIONS.glob("*.py"))]


@contextmanager
def _operations(conn: sa.Connection) -> Iterator[None]:
    # Same options as alembic/env.py: target_metadata gives constraints their real names.
    context = MigrationContext.configure(
        conn, opts={"render_as_batch": True, "target_metadata": Base.metadata}
    )
    with Operations.context(context):
        yield


def _status_check_sql(conn: sa.Connection) -> str:
    sql = conn.exec_driver_sql("SELECT sql FROM sqlite_master WHERE name = 'blogs'").scalar()
    assert isinstance(sql, str)
    return sql


def _insert_blog(conn: sa.Connection, status: str) -> None:
    conn.exec_driver_sql(
        "INSERT INTO blogs (id, topic, title, status, options, content_md, revision_count,"
        " created_at, updated_at) VALUES (?, 't', 't', ?, '{}', '', 0, '2026-01-01', '2026-01-01')",
        (uuid.uuid4().hex, status),
    )


def test_migrations_match_models_on_sqlite() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        with _operations(conn):
            for migration in MIGRATIONS:
                migration.upgrade()
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_0003_allows_awaiting_review_and_downgrades_cleanly() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        with _operations(conn):
            for migration in MIGRATIONS:
                migration.upgrade()
        assert "'awaiting_review'" in _status_check_sql(conn)
        _insert_blog(conn, "awaiting_review")  # allowed now

        with _operations(conn):
            MIGRATIONS[-1].downgrade()
        sql = _status_check_sql(conn)
        assert "'awaiting_review'" not in sql
        assert "draft" not in sql
        status, error = conn.exec_driver_sql("SELECT status, error FROM blogs").one()
        assert status == "failed"  # moved out of the removed status
        assert error

        with pytest.raises(sa.exc.IntegrityError):  # the old constraint is back
            _insert_blog(conn, "awaiting_review")
