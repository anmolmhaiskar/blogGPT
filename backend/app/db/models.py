"""ORM table definitions (SQLAlchemy 2.x). Think: a Prisma schema written as Python classes.

Portability rules (so we can move off Postgres later):
- Only generic column types (Uuid, String, Text, DateTime, JSON). No postgresql.* imports.
- Ids and timestamps are created in Python, not by database functions.
- `role` is a VARCHAR + CHECK constraint, not a Postgres-only ENUM type.
- Every constraint gets a predictable name (naming_convention), so Alembic writes
  the same migration on every database.

Only the SQL repository (db/repositories/sql.py) uses these classes. The rest of the app
works with the plain domain objects in app/domain.py.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Enum, ForeignKey, Integer, MetaData, String, Text, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.blog.domain import BLOG_TITLE_MAX_LENGTH, TOPIC_MAX_LENGTH, BlogStatus
from app.domain import Role

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

TITLE_MAX_LENGTH = 200


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    """Some databases (SQLite) hand back timezone-less datetimes; we always store UTC."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class ConversationRow(Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    title: Mapped[str] = mapped_column(String(TITLE_MAX_LENGTH))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Indexed: the sidebar sorts by it, and the frontend cache compares it.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )


class MessageRow(Base):
    __tablename__ = "messages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[Role] = mapped_column(
        Enum(
            Role,
            name="message_role",
            native_enum=False,  # VARCHAR + CHECK: works on every database
            create_constraint=True,
            length=16,
            values_callable=lambda enum: [member.value for member in enum],
        )
    )
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------------------------------------------------------------------
# Blog Writer (docs/BLOG_AGENT_DESIGN.md)
# ---------------------------------------------------------------------------

# Generic JSON (not Postgres-only JSONB). none_as_null: Python None is stored as SQL NULL,
# not as the JSON text "null", so "IS NULL" means "not set yet" on every database.
NullableJSON = JSON(none_as_null=True)


class BlogRow(Base):
    __tablename__ = "blogs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    topic: Mapped[str] = mapped_column(String(TOPIC_MAX_LENGTH))
    title: Mapped[str] = mapped_column(String(BLOG_TITLE_MAX_LENGTH))
    status: Mapped[BlogStatus] = mapped_column(
        Enum(
            BlogStatus,
            name="blog_status",
            native_enum=False,  # VARCHAR + CHECK, like messages.role
            create_constraint=True,
            length=32,
            values_callable=lambda enum: [member.value for member in enum],
        )
    )
    stage: Mapped[str | None] = mapped_column(String(40))
    # JSON values are always replaced whole by the repository, never edited in place:
    # SQLAlchemy does not notice `row.outline["title"] = ...`, so that would silently not save.
    options: Mapped[dict[str, Any]] = mapped_column(JSON)
    outline: Mapped[dict[str, Any] | None] = mapped_column(NullableJSON)
    sources: Mapped[list[dict[str, Any]] | None] = mapped_column(NullableJSON)
    content_md: Mapped[str] = mapped_column(Text, default="")
    draft: Mapped[dict[str, Any] | None] = mapped_column(NullableJSON)  # BlogDraft (0003)
    evaluation: Mapped[dict[str, Any] | None] = mapped_column(NullableJSON)
    revision_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)  # safe to show the user; details go to logs
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Indexed: the blogs list sorts by it (and the frontend can cache by it, like chat).
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )


class BlogImageRow(Base):
    """One generated image. Only the *record* lives here; the file is in MediaStorage."""

    __tablename__ = "blog_images"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    blog_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("blogs.id", ondelete="CASCADE"), index=True
    )
    section_index: Mapped[int] = mapped_column(Integer)
    prompt: Mapped[str] = mapped_column(Text)
    alt_text: Mapped[str] = mapped_column(String(300))
    storage_key: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
