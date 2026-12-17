"""Request body + streamed events for POST /api/chat/stream."""

import uuid
from typing import Literal, Self

from pydantic import BaseModel, model_validator

from app.core.config import get_settings


class ChatRequest(BaseModel):
    conversation_id: uuid.UUID
    message: str = ""
    # True = "regenerate the last answer": the server reuses the last user message
    # it already has, so `message` is ignored.
    regenerate: bool = False

    @model_validator(mode="after")
    def _check_message(self) -> Self:
        self.message = self.message.strip()
        if self.regenerate:
            return self
        if not self.message:
            raise ValueError("message must not be empty")
        limit = get_settings().max_input_chars
        if len(self.message) > limit:
            raise ValueError(f"message is longer than {limit} characters")
        return self


# ---- Server-Sent Event payloads (must match `StreamEvent` in frontend/src/types/chat.ts) ----


class TokenEvent(BaseModel):
    type: Literal["token"] = "token"
    content: str


class ToolStartEvent(BaseModel):
    type: Literal["tool_start"] = "tool_start"
    name: str


class ToolEndEvent(BaseModel):
    type: Literal["tool_end"] = "tool_end"
    name: str


class DoneEvent(BaseModel):
    # camelCase field names here because the frontend's existing event type uses them.
    type: Literal["done"] = "done"
    conversationId: str  # noqa: N815
    updatedAt: str  # noqa: N815 - the frontend cache compares this with GET /api/conversations


class ErrorEvent(BaseModel):
    type: Literal["error"] = "error"
    message: str


StreamEvent = TokenEvent | ToolStartEvent | ToolEndEvent | DoneEvent | ErrorEvent
