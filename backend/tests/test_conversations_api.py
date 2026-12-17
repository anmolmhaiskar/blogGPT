import uuid

from app.db.repositories.sql import SqlConversationRepository
from app.domain import NewMessage, Role
from tests.conftest import ClientFactory


async def _seed(repo: SqlConversationRepository) -> uuid.UUID:
    cid = uuid.uuid4()
    await repo.create_conversation(cid, "Seeded")
    await repo.add_messages(cid, [NewMessage(Role.USER, "hi"), NewMessage(Role.ASSISTANT, "yo")])
    return cid


async def test_list_conversations(
    make_client: ClientFactory, sqlite_repo: SqlConversationRepository
) -> None:
    cid = await _seed(sqlite_repo)
    async with make_client(None) as client:
        resp = await client.get("/api/conversations")
    assert resp.status_code == 200
    [item] = resp.json()
    assert item["id"] == str(cid)
    assert item["title"] == "Seeded"
    assert set(item) == {"id", "title", "created_at", "updated_at"}


async def test_list_messages(
    make_client: ClientFactory, sqlite_repo: SqlConversationRepository
) -> None:
    cid = await _seed(sqlite_repo)
    async with make_client(None) as client:
        resp = await client.get(f"/api/conversations/{cid}/messages")
    assert resp.status_code == 200
    assert [(m["role"], m["content"]) for m in resp.json()] == [
        ("user", "hi"),
        ("assistant", "yo"),
    ]


async def test_missing_conversation_is_404_with_error_shape(make_client: ClientFactory) -> None:
    async with make_client(None) as client:
        resp = await client.get(f"/api/conversations/{uuid.uuid4()}/messages")
    assert resp.status_code == 404
    assert resp.json() == {"error": {"code": "not_found", "message": "Conversation not found."}}


async def test_rename(make_client: ClientFactory, sqlite_repo: SqlConversationRepository) -> None:
    cid = await _seed(sqlite_repo)
    async with make_client(None) as client:
        resp = await client.patch(f"/api/conversations/{cid}", json={"title": "  Renamed  "})
        blank = await client.patch(f"/api/conversations/{cid}", json={"title": "   "})
    assert resp.status_code == 200
    assert resp.json()["title"] == "Renamed"
    assert blank.status_code == 422
    assert blank.json()["error"]["code"] == "validation_error"


async def test_delete(make_client: ClientFactory, sqlite_repo: SqlConversationRepository) -> None:
    cid = await _seed(sqlite_repo)
    async with make_client(None) as client:
        first = await client.delete(f"/api/conversations/{cid}")
        second = await client.delete(f"/api/conversations/{cid}")
    assert first.status_code == 204
    assert second.status_code == 404
    assert await sqlite_repo.get_conversation(cid) is None


async def test_bad_uuid_is_422(make_client: ClientFactory) -> None:
    async with make_client(None) as client:
        resp = await client.get("/api/conversations/not-a-uuid/messages")
    assert resp.status_code == 422
