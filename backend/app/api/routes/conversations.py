"""Conversation endpoints (mounted under /api). Thin: parse → call service → shape response."""

import uuid

from fastapi import APIRouter, status

from app.api.deps import RepositoryDep
from app.schemas.conversation import ConversationOut, MessageOut, RenameConversationIn
from app.services import conversations as service

router = APIRouter(prefix="/conversations", tags=["conversations"])


@router.get("")
async def list_conversations(repo: RepositoryDep) -> list[ConversationOut]:
    """All conversations, newest first. Small (no messages): the frontend's cache check."""
    return [ConversationOut.model_validate(c) for c in await service.list_conversations(repo)]


@router.get("/{conversation_id}/messages")
async def list_messages(conversation_id: uuid.UUID, repo: RepositoryDep) -> list[MessageOut]:
    messages = await service.list_messages(repo, conversation_id)
    return [MessageOut.model_validate(m) for m in messages]


@router.patch("/{conversation_id}")
async def rename_conversation(
    conversation_id: uuid.UUID, body: RenameConversationIn, repo: RepositoryDep
) -> ConversationOut:
    conversation = await service.rename_conversation(repo, conversation_id, body.title)
    return ConversationOut.model_validate(conversation)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(conversation_id: uuid.UUID, repo: RepositoryDep) -> None:
    await service.delete_conversation(repo, conversation_id)
