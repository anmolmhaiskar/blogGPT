"""The storage "interface". Services depend on this, never on SQLAlchemy.

To store data somewhere else (MongoDB, DynamoDB, ...), write a new class with these methods
and return it from `create_repository()` in `app/db/repositories/__init__.py`.
Nothing else in the app changes.

`Protocol` is Python's version of a TypeScript `interface`: any class with matching
methods fits; it doesn't have to inherit from it (structural typing, like TS).
"""

import uuid
from typing import Protocol

from app.domain import Conversation, Message, NewMessage


class ConversationRepository(Protocol):
    async def list_conversations(self) -> list[Conversation]:
        """All conversations, most recently updated first."""
        ...

    async def get_conversation(self, conversation_id: uuid.UUID) -> Conversation | None: ...

    async def create_conversation(self, conversation_id: uuid.UUID, title: str) -> Conversation:
        """Create it, or return the existing one if that id is already taken."""
        ...

    async def rename_conversation(
        self, conversation_id: uuid.UUID, title: str
    ) -> Conversation | None:
        """None if it doesn't exist. Does not change updated_at (messages didn't change)."""
        ...

    async def delete_conversation(self, conversation_id: uuid.UUID) -> bool:
        """Delete it and its messages. False if it didn't exist."""
        ...

    async def list_messages(self, conversation_id: uuid.UUID) -> list[Message]:
        """Messages in the order they were written."""
        ...

    async def add_messages(
        self, conversation_id: uuid.UUID, messages: list[NewMessage]
    ) -> Conversation:
        """Save messages and bump updated_at, all-or-nothing.

        Raises ConversationNotFoundError if the conversation doesn't exist.
        """
        ...

    async def delete_messages(
        self, conversation_id: uuid.UUID, message_ids: list[uuid.UUID]
    ) -> Conversation:
        """Delete these messages and bump updated_at.

        Raises ConversationNotFoundError if the conversation doesn't exist.
        """
        ...

    async def close(self) -> None:
        """Release connections (called on app shutdown)."""
        ...
