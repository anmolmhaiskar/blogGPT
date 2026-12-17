"""The hand-written migration must create exactly what the models describe."""

import importlib.util
from pathlib import Path

import sqlalchemy as sa

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from app.db.models import Base

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def _load(path: Path) -> object:
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migrations_match_models_on_sqlite() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        context = MigrationContext.configure(conn, opts={"render_as_batch": True})
        with Operations.context(context):
            for path in sorted(VERSIONS.glob("*.py")):
                _load(path).upgrade()  # type: ignore[attr-defined]
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []
