"""SQL implementation of ConversationRepository (SQLAlchemy, any SQL database).

Each method opens its own short session/transaction, so callers never manage sessions.
That matters for streaming: the chat stream keeps running after the route function has
returned, so a per-request session would already be closed.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.db.models import ConversationRow, MessageRow, utcnow
from app.db.session import create_sessionmaker
from app.domain import Conversation, ConversationNotFoundError, Message, NewMessage


def _as_utc(value: datetime) -> datetime:
    # Some databases (SQLite) hand back timezone-less datetimes; we always store UTC.
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _to_conversation(row: ConversationRow) -> Conversation:
    return Conversation(
        id=row.id,
        title=row.title,
        created_at=_as_utc(row.created_at),
        updated_at=_as_utc(row.updated_at),
    )


def _to_message(row: MessageRow) -> Message:
    return Message(
        id=row.id,
        conversation_id=row.conversation_id,
        role=row.role,
        content=row.content,
        created_at=_as_utc(row.created_at),
    )


class SqlConversationRepository:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine
        self._sessions = create_sessionmaker(engine)

    async def list_conversations(self) -> list[Conversation]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(ConversationRow).order_by(ConversationRow.updated_at.desc())
            )
            return [_to_conversation(r) for r in rows]

    async def get_conversation(self, conversation_id: uuid.UUID) -> Conversation | None:
        async with self._sessions() as session:
            row = await session.get(ConversationRow, conversation_id)
            return _to_conversation(row) if row else None

    async def create_conversation(self, conversation_id: uuid.UUID, title: str) -> Conversation:
        now = utcnow()
        try:
            async with self._sessions() as session, session.begin():
                row = ConversationRow(
                    id=conversation_id, title=title, created_at=now, updated_at=now
                )
                session.add(row)
            return _to_conversation(row)
        except IntegrityError:
            # Two requests raced to create the same id: the other one won, use it.
            # (Portable alternative to Postgres-only "INSERT ... ON CONFLICT".)
            existing = await self.get_conversation(conversation_id)
            if existing is None:
                raise
            return existing

    async def rename_conversation(
        self, conversation_id: uuid.UUID, title: str
    ) -> Conversation | None:
        async with self._sessions() as session, session.begin():
            row = await session.get(ConversationRow, conversation_id)
            if row is None:
                return None
            row.title = title
        return _to_conversation(row)

    async def delete_conversation(self, conversation_id: uuid.UUID) -> bool:
        async with self._sessions() as session, session.begin():
            row = await session.get(ConversationRow, conversation_id)
            if row is None:
                return False
            # Delete messages explicitly instead of relying only on ON DELETE CASCADE,
            # so behaviour is identical on databases where cascades are off or missing.
            await session.execute(
                delete(MessageRow).where(MessageRow.conversation_id == conversation_id)
            )
            await session.delete(row)
        return True

    async def list_messages(self, conversation_id: uuid.UUID) -> list[Message]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(MessageRow)
                .where(MessageRow.conversation_id == conversation_id)
                .order_by(MessageRow.created_at, MessageRow.id)
            )
            return [_to_message(r) for r in rows]

    async def add_messages(
        self, conversation_id: uuid.UUID, messages: list[NewMessage]
    ) -> Conversation:
        async with self._sessions() as session, session.begin():
            conversation = await self._get_or_raise(session, conversation_id)
            now = utcnow()
            for offset, message in enumerate(messages):
                session.add(
                    MessageRow(
                        conversation_id=conversation_id,
                        role=message.role,
                        content=message.content,
                        # +1µs each so messages saved together keep their order.
                        created_at=now + timedelta(microseconds=offset),
                    )
                )
            conversation.updated_at = now + timedelta(microseconds=len(messages))
        return _to_conversation(conversation)

    async def delete_messages(
        self, conversation_id: uuid.UUID, message_ids: list[uuid.UUID]
    ) -> Conversation:
        async with self._sessions() as session, session.begin():
            conversation = await self._get_or_raise(session, conversation_id)
            if message_ids:
                await session.execute(
                    delete(MessageRow).where(
                        MessageRow.conversation_id == conversation_id,
                        MessageRow.id.in_(message_ids),
                    )
                )
            conversation.updated_at = utcnow()
        return _to_conversation(conversation)

    async def close(self) -> None:
        await self._engine.dispose()

    @staticmethod
    async def _get_or_raise(session: AsyncSession, conversation_id: uuid.UUID) -> ConversationRow:
        row = await session.get(ConversationRow, conversation_id)
        if row is None:
            raise ConversationNotFoundError(str(conversation_id))
        return row
