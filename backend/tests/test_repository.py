"""Contract tests for the repository. They run once per database backend (see conftest `repo`),
which is how we prove the code isn't tied to Postgres."""

import uuid

import pytest

from app.db.repositories.sql import SqlConversationRepository
from app.domain import ConversationNotFoundError, NewMessage, Role


async def test_create_and_get(repo: SqlConversationRepository) -> None:
    cid = uuid.uuid4()
    created = await repo.create_conversation(cid, "Hello")
    fetched = await repo.get_conversation(cid)
    assert fetched == created
    assert fetched.title == "Hello"
    assert fetched.updated_at.tzinfo is not None  # always timezone-aware, on every database


async def test_create_twice_returns_existing(repo: SqlConversationRepository) -> None:
    cid = uuid.uuid4()
    first = await repo.create_conversation(cid, "First")
    second = await repo.create_conversation(cid, "Second")
    assert second.title == first.title == "First"


async def test_get_missing_returns_none(repo: SqlConversationRepository) -> None:
    assert await repo.get_conversation(uuid.uuid4()) is None


async def test_messages_keep_order_and_bump_updated_at(repo: SqlConversationRepository) -> None:
    cid = uuid.uuid4()
    created = await repo.create_conversation(cid, "Chat")
    updated = await repo.add_messages(
        cid, [NewMessage(Role.USER, "hi"), NewMessage(Role.ASSISTANT, "hello!")]
    )
    messages = await repo.list_messages(cid)
    assert [(m.role, m.content) for m in messages] == [
        (Role.USER, "hi"),
        (Role.ASSISTANT, "hello!"),
    ]
    assert updated.updated_at > created.updated_at


async def test_list_conversations_newest_first(repo: SqlConversationRepository) -> None:
    older, newer = uuid.uuid4(), uuid.uuid4()
    await repo.create_conversation(older, "older")
    await repo.create_conversation(newer, "newer")
    await repo.add_messages(older, [NewMessage(Role.USER, "bump")])  # older is now most recent
    assert [c.id for c in await repo.list_conversations()] == [older, newer]


async def test_rename_keeps_updated_at(repo: SqlConversationRepository) -> None:
    cid = uuid.uuid4()
    created = await repo.create_conversation(cid, "Old")
    renamed = await repo.rename_conversation(cid, "New")
    assert renamed is not None
    assert renamed.title == "New"
    assert renamed.updated_at == created.updated_at
    assert await repo.rename_conversation(uuid.uuid4(), "x") is None


async def test_delete_removes_messages(repo: SqlConversationRepository) -> None:
    cid = uuid.uuid4()
    await repo.create_conversation(cid, "Chat")
    await repo.add_messages(cid, [NewMessage(Role.USER, "hi")])
    assert await repo.delete_conversation(cid) is True
    assert await repo.get_conversation(cid) is None
    assert await repo.list_messages(cid) == []
    assert await repo.delete_conversation(cid) is False


async def test_delete_messages(repo: SqlConversationRepository) -> None:
    cid = uuid.uuid4()
    await repo.create_conversation(cid, "Chat")
    await repo.add_messages(cid, [NewMessage(Role.USER, "a"), NewMessage(Role.ASSISTANT, "b")])
    first, second = await repo.list_messages(cid)
    await repo.delete_messages(cid, [second.id])
    assert [m.id for m in await repo.list_messages(cid)] == [first.id]


async def test_writes_to_missing_conversation_raise(repo: SqlConversationRepository) -> None:
    with pytest.raises(ConversationNotFoundError):
        await repo.add_messages(uuid.uuid4(), [NewMessage(Role.USER, "hi")])
    with pytest.raises(ConversationNotFoundError):
        await repo.delete_messages(uuid.uuid4(), [])
