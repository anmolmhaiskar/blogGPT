"""Plain data objects shared by every layer. No database or web imports here on purpose.

Like TypeScript types in a `types.ts`: routes, services, agent and repositories all use these,
so nothing outside `app/db` ever sees a SQLAlchemy object.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class Role(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


@dataclass(frozen=True, slots=True)
class Conversation:
    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class Message:
    id: uuid.UUID
    conversation_id: uuid.UUID
    role: Role
    content: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class NewMessage:
    """A message to be saved; the repository assigns id and created_at."""

    role: Role
    content: str


class ConversationNotFoundError(LookupError):
    """Raised when a conversation id doesn't exist."""
