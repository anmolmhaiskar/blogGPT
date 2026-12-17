"""Request/response shapes for /api/conversations (Pydantic ≈ zod)."""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.db.models import TITLE_MAX_LENGTH
from app.domain import Role


class ConversationOut(BaseModel):
    # from_attributes: build it straight from our dataclasses (ConversationOut.model_validate(c)).
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    role: Role
    content: str
    created_at: datetime


class RenameConversationIn(BaseModel):
    # strip_whitespace runs first, so "   " becomes "" and then fails min_length.
    title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TITLE_MAX_LENGTH)
    ]
