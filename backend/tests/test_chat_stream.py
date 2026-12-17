import json
import uuid
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage

from app.agent.graph import build_agent
from app.agent.tools import TOOLS, make_web_search_tool
from app.db.repositories.sql import SqlConversationRepository
from app.domain import Role
from app.schemas.chat import ChatRequest, ErrorEvent
from app.services.chat import stream_chat
from tests.conftest import ClientFactory
from tests.fakes import FailingChatModel, FakeSearchClient, ScriptedChatModel, ask_tool


def parse_sse(body: str) -> list[dict[str, Any]]:
    """Parse the stream the same way the frontend does: split on blank lines, read `data:`."""
    events = []
    for frame in body.split("\n\n"):
        data = "\n".join(line[5:].strip() for line in frame.split("\n") if line.startswith("data:"))
        if data:
            events.append(json.loads(data))
    return events


async def _chat(client: Any, cid: uuid.UUID, message: str, **extra: Any) -> list[dict[str, Any]]:
    resp = await client.post(
        "/api/chat/stream", json={"conversation_id": str(cid), "message": message, **extra}
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    return parse_sse(resp.text)


async def test_streams_tokens_and_saves_both_messages(
    make_client: ClientFactory, sqlite_repo: SqlConversationRepository
) -> None:
    cid = uuid.uuid4()
    model = ScriptedChatModel(replies=[AIMessage("Hello there friend")])
    async with make_client(model) as client:
        events = await _chat(client, cid, "Hi!")

    tokens = [e["content"] for e in events if e["type"] == "token"]
    assert "".join(tokens) == "Hello there friend"
    assert len(tokens) > 1  # really streamed, not one big blob
    done = events[-1]
    assert done["type"] == "done"
    assert done["conversationId"] == str(cid)

    conversation = await sqlite_repo.get_conversation(cid)
    assert conversation is not None
    assert conversation.title == "Hi!"
    assert done["updatedAt"] == conversation.updated_at.isoformat()  # what the cache compares
    saved = await sqlite_repo.list_messages(cid)
    assert [(m.role, m.content) for m in saved] == [
        (Role.USER, "Hi!"),
        (Role.ASSISTANT, "Hello there friend"),
    ]


async def test_tool_events(make_client: ClientFactory) -> None:
    model = ScriptedChatModel(
        replies=[ask_tool("calculator", {"expression": "12*7"}), AIMessage("It is 84")]
    )
    async with make_client(model) as client:
        events = await _chat(client, uuid.uuid4(), "what is 12*7?")
    kinds = [e["type"] for e in events]
    assert kinds.index("tool_start") < kinds.index("tool_end") < kinds.index("token")
    assert {"type": "tool_start", "name": "calculator"} in events
    # The model's second call saw the tool's answer.
    assert model.seen[1][-1].content == "84"


async def test_history_is_sent_to_the_model(make_client: ClientFactory) -> None:
    cid = uuid.uuid4()
    model = ScriptedChatModel(replies=[AIMessage("one"), AIMessage("two")])
    async with make_client(model) as client:
        await _chat(client, cid, "first")
        await _chat(client, cid, "second")
    sent = [m.content for m in model.seen[1] if isinstance(m, HumanMessage | AIMessage)]
    assert sent == ["first", "one", "second"]


async def test_regenerate_replaces_last_answer(
    make_client: ClientFactory, sqlite_repo: SqlConversationRepository
) -> None:
    cid = uuid.uuid4()
    model = ScriptedChatModel(replies=[AIMessage("bad answer"), AIMessage("better answer")])
    async with make_client(model) as client:
        await _chat(client, cid, "question")
        await _chat(client, cid, "question", regenerate=True)
    saved = await sqlite_repo.list_messages(cid)
    assert [m.content for m in saved] == ["question", "better answer"]


async def test_regenerate_unknown_conversation_sends_error_event(
    make_client: ClientFactory,
) -> None:
    async with make_client(ScriptedChatModel(replies=[AIMessage("x")])) as client:
        events = await _chat(client, uuid.uuid4(), "", regenerate=True)
    assert events == [{"type": "error", "message": "Conversation not found."}]


async def test_model_failure_sends_error_then_done(
    make_client: ClientFactory, sqlite_repo: SqlConversationRepository
) -> None:
    cid = uuid.uuid4()
    async with make_client(FailingChatModel()) as client:
        events = await _chat(client, cid, "hi")
    assert [e["type"] for e in events] == ["error", "done"]
    assert "model exploded" not in events[0]["message"]  # internals never leak
    assert [m.role for m in await sqlite_repo.list_messages(cid)] == [Role.USER]


async def test_step_limit(sqlite_repo: SqlConversationRepository) -> None:
    looping = ScriptedChatModel(replies=[ask_tool("calculator", {"expression": "1+1"})])
    request = ChatRequest(conversation_id=uuid.uuid4(), message="loop forever")
    events = [
        e
        async for e in stream_chat(
            sqlite_repo, build_agent(looping), request, max_steps=2, max_history=50
        )
    ]
    assert any(isinstance(e, ErrorEvent) and "too many steps" in e.message for e in events)


async def test_web_search_in_the_agent_loop(sqlite_repo: SqlConversationRepository) -> None:
    search = FakeSearchClient(
        {"results": [{"title": "Rates", "url": "https://rates.example", "content": "5.25%"}]}
    )
    model = ScriptedChatModel(
        replies=[
            ask_tool("web_search", {"query": "current interest rate"}),
            AIMessage("It is 5.25% [Rates](https://rates.example)"),
        ]
    )
    agent = build_agent(model, [*TOOLS, make_web_search_tool(search, max_results=5)])
    request = ChatRequest(conversation_id=uuid.uuid4(), message="interest rate now?")

    events = [
        e.model_dump()
        async for e in stream_chat(sqlite_repo, agent, request, max_steps=10, max_history=50)
    ]

    kinds = [e["type"] for e in events]
    assert kinds.index("tool_start") < kinds.index("tool_end") < kinds.index("token")
    assert {"type": "tool_start", "name": "web_search"} in events
    assert search.queries[0]["query"] == "current interest rate"
    assert "https://rates.example" in model.seen[1][-1].content  # the LLM got the results


async def test_validation(make_client: ClientFactory) -> None:
    async with make_client(ScriptedChatModel(replies=[AIMessage("x")])) as client:
        empty = await client.post(
            "/api/chat/stream", json={"conversation_id": str(uuid.uuid4()), "message": "  "}
        )
        too_long = await client.post(
            "/api/chat/stream",
            json={"conversation_id": str(uuid.uuid4()), "message": "x" * 8001},
        )
    assert empty.status_code == 422
    assert too_long.status_code == 422
    assert too_long.json()["error"]["code"] == "validation_error"


async def test_no_api_key_returns_503(make_client: ClientFactory) -> None:
    async with make_client(None) as client:
        resp = await client.post(
            "/api/chat/stream", json={"conversation_id": str(uuid.uuid4()), "message": "hi"}
        )
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "service_unavailable"
