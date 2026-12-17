"""Chat business logic: history in → agent → streamed events out → reply saved.

`stream_chat` is an *async generator* (`async def` + `yield`). Python's version of a JS
`async function*`: the route loops over it with `async for` and sends each event to the
browser as soon as it is produced.
"""

import asyncio
import logging
import time
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Coroutine
from typing import Any

from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    ToolMessage,
)
from langgraph.errors import GraphRecursionError

from app.agent.graph import AGENT_NODE, TOOLS_NODE, Agent, recursion_limit
from app.core.errors import AppError, NotFoundError
from app.db.repositories.base import ConversationRepository
from app.domain import Conversation, ConversationNotFoundError, Message, NewMessage, Role
from app.schemas.chat import (
    ChatRequest,
    DoneEvent,
    ErrorEvent,
    StreamEvent,
    TokenEvent,
    ToolEndEvent,
    ToolStartEvent,
)

logger = logging.getLogger(__name__)

TITLE_CHARS = 40  # same rule as the frontend's sidebar title

# Keeps background tasks referenced until they finish (asyncio only holds weak references).
_background_tasks: set[asyncio.Task[Any]] = set()


def make_title(message: str) -> str:
    return f"{message[:TITLE_CHARS]}…" if len(message) > TITLE_CHARS else message


async def stream_chat(
    repo: ConversationRepository,
    agent: Agent,
    request: ChatRequest,
    *,
    max_steps: int,
    max_history: int,
) -> AsyncIterator[StreamEvent]:
    conversation_id = request.conversation_id
    try:
        history = await _prepare_history(repo, request)
    except AppError as exc:
        yield ErrorEvent(message=exc.message)
        return

    reply_parts: list[str] = []
    tool_calls: list[str] = []  # names, in call order: shows *what* the agent kept doing
    started = time.monotonic()
    logger.info(
        "chat start conversation=%s history=%d regenerate=%s max_steps=%d",
        conversation_id,
        len(history),
        request.regenerate,
        max_steps,
    )
    try:
        stream = agent.astream(
            {"messages": _to_langchain(history[-max_history:])},
            {
                "recursion_limit": recursion_limit(max_steps),
                # Show up in LangSmith: a readable run name and filterable tags/metadata.
                "run_name": "chat",
                "tags": ["convogpt"],
                "metadata": {
                    "conversation_id": str(conversation_id),
                    "regenerate": request.regenerate,
                },
            },
            stream_mode=["messages", "updates"],
        )
        async for mode, chunk in stream:
            for event in _to_events(mode, chunk):
                if isinstance(event, TokenEvent):
                    reply_parts.append(event.content)
                elif isinstance(event, ToolStartEvent):
                    tool_calls.append(event.name)
                yield event
    except asyncio.CancelledError:
        # The browser disconnected (user pressed Stop). Keep what was already shown to them.
        # Saved in a background task because this one is being cancelled.
        logger.info(
            "chat cancelled by client conversation=%s tools=%s", conversation_id, tool_calls
        )
        _run_in_background(_save_reply(repo, conversation_id, reply_parts))
        raise
    except GraphRecursionError:
        logger.warning(
            "chat hit the step limit conversation=%s limit=%d tool_calls=%d tools=%s",
            conversation_id,
            max_steps,
            len(tool_calls),
            dict(Counter(tool_calls)),
        )
        yield ErrorEvent(message="Stopped: the assistant took too many steps.")
    except Exception:
        logger.exception("Agent failed for conversation %s", conversation_id)
        yield ErrorEvent(message="The assistant failed to respond. Please try again.")
    else:
        logger.info(
            "chat done conversation=%s tool_calls=%d reply_chars=%d elapsed=%.2fs",
            conversation_id,
            len(tool_calls),
            sum(len(p) for p in reply_parts),
            time.monotonic() - started,
        )

    conversation = await _save_reply(repo, conversation_id, reply_parts)
    if conversation is not None:
        yield DoneEvent(
            conversationId=str(conversation.id), updatedAt=conversation.updated_at.isoformat()
        )


async def _prepare_history(repo: ConversationRepository, request: ChatRequest) -> list[Message]:
    """Store the new user message (or rewind for regenerate) and return the full history."""
    conversation_id = request.conversation_id

    if request.regenerate:
        if await repo.get_conversation(conversation_id) is None:
            raise NotFoundError("Conversation not found.")
        messages = await repo.list_messages(conversation_id)
        last_user = next(
            (i for i in range(len(messages) - 1, -1, -1) if messages[i].role == Role.USER), None
        )
        if last_user is None:
            raise AppError("There is no message to regenerate.")
        stale = [m.id for m in messages[last_user + 1 :]]
        await repo.delete_messages(conversation_id, stale)
        return messages[: last_user + 1]

    if await repo.get_conversation(conversation_id) is None:
        await repo.create_conversation(conversation_id, make_title(request.message))
    await repo.add_messages(conversation_id, [NewMessage(Role.USER, request.message)])
    return await repo.list_messages(conversation_id)


def _to_langchain(history: list[Message]) -> list[BaseMessage]:
    converted: list[BaseMessage] = []
    for message in history:
        if message.role == Role.USER:
            converted.append(HumanMessage(message.content))
        elif message.role == Role.ASSISTANT:
            converted.append(AIMessage(message.content))
    return converted


def _to_events(mode: str, chunk: Any) -> list[StreamEvent]:
    """Translate LangGraph stream output into our small event vocabulary."""
    if mode == "messages":
        # chunk = (message piece, metadata). Only text the LLM writes is a "token".
        piece, metadata = chunk
        if metadata.get("langgraph_node") == AGENT_NODE and isinstance(piece, AIMessageChunk):
            text = _text_of(piece.content)
            return [TokenEvent(content=text)] if text else []
        return []

    if mode == "updates":
        # chunk = {node_name: state_update} after a node finishes.
        events: list[StreamEvent] = []
        for node, update in chunk.items():
            for message in (update or {}).get("messages", []):
                if node == AGENT_NODE and isinstance(message, AIMessage):
                    for call in message.tool_calls:
                        # Arguments contain the user's words, so they are DEBUG-only.
                        logger.info("tool call: %s", call["name"])
                        logger.debug("tool call args: %s %s", call["name"], _clip(call["args"]))
                        events.append(ToolStartEvent(name=call["name"]))
                elif node == TOOLS_NODE and isinstance(message, ToolMessage):
                    logger.info(
                        "tool result: %s status=%s chars=%d",
                        message.name,
                        message.status,
                        len(str(message.content)),
                    )
                    logger.debug("tool result body: %s %s", message.name, _clip(message.content))
                    events.append(ToolEndEvent(name=message.name or "tool"))
        return events

    return []


def _clip(value: Any, limit: int = 300) -> str:
    """Shorten a value for a log line."""
    text = str(value).replace("\n", " ")
    return text if len(text) <= limit else text[:limit] + "…"


def _text_of(content: str | list[Any]) -> str:
    # Most models send a string; some send a list of parts like [{"type": "text", "text": "..."}].
    if isinstance(content, str):
        return content
    return "".join(
        part.get("text", "") if isinstance(part, dict) else str(part) for part in content
    )


async def _save_reply(
    repo: ConversationRepository, conversation_id: uuid.UUID, parts: list[str]
) -> Conversation | None:
    """Save the assistant's reply (if any). Returns the conversation, or None if it's gone."""
    reply = "".join(parts).strip()
    try:
        if reply:
            return await repo.add_messages(conversation_id, [NewMessage(Role.ASSISTANT, reply)])
        return await repo.get_conversation(conversation_id)
    except ConversationNotFoundError:
        return None  # deleted while the reply was streaming


def _run_in_background(coro: Coroutine[Any, Any, Any]) -> None:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
