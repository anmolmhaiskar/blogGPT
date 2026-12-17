"""Conversation business logic. Depends only on the repository *interface*."""

import uuid

from app.core.errors import NotFoundError
from app.db.repositories.base import ConversationRepository
from app.domain import Conversation, Message

NOT_FOUND = "Conversation not found."


async def list_conversations(repo: ConversationRepository) -> list[Conversation]:
    return await repo.list_conversations()


async def list_messages(repo: ConversationRepository, conversation_id: uuid.UUID) -> list[Message]:
    if await repo.get_conversation(conversation_id) is None:
        raise NotFoundError(NOT_FOUND)
    return await repo.list_messages(conversation_id)


async def rename_conversation(
    repo: ConversationRepository, conversation_id: uuid.UUID, title: str
) -> Conversation:
    conversation = await repo.rename_conversation(conversation_id, title)
    if conversation is None:
        raise NotFoundError(NOT_FOUND)
    return conversation


async def delete_conversation(repo: ConversationRepository, conversation_id: uuid.UUID) -> None:
    if not await repo.delete_conversation(conversation_id):
        raise NotFoundError(NOT_FOUND)
