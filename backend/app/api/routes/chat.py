"""POST /api/chat/stream: send a message, get the reply back as Server-Sent Events.

Each event is one line `data: {...json...}` followed by a blank line, e.g.
    data: {"type": "token", "content": "Hel"}
Express parallel: res.write(`data: ${JSON.stringify(evt)}\\n\\n`) in a loop.
"""

from collections.abc import AsyncIterator

from fastapi import APIRouter
from sse_starlette import EventSourceResponse

from app.api.deps import AgentDep, RepositoryDep
from app.core.config import get_settings
from app.schemas.chat import ChatRequest
from app.services.chat import stream_chat

router = APIRouter(prefix="/chat", tags=["chat"])


@router.post("/stream", response_class=EventSourceResponse)
async def chat_stream(
    body: ChatRequest, repo: RepositoryDep, agent: AgentDep
) -> EventSourceResponse:
    settings = get_settings()

    async def events() -> AsyncIterator[dict[str, str]]:
        async for event in stream_chat(
            repo,
            agent,
            body,
            max_steps=settings.agent_max_steps,
            max_history=settings.max_history_messages,
        ):
            yield {"data": event.model_dump_json()}

    # ping: a comment line every 15 s keeps proxies from closing a quiet connection.
    # sep="\n": the library defaults to "\r\n"; the frontend splits events on "\n\n".
    return EventSourceResponse(events(), ping=15, sep="\n")
