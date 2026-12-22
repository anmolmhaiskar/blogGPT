"""Request/response shapes for /api/blogs (Pydantic ≈ zod)."""

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.blog.domain import TOPIC_MAX_LENGTH, Blog, BlogOptions, BlogStatus, Outline, Source
from app.blog.writing import MAX_EDIT_ROUNDS, MAX_INSTRUCTION_CHARS

ReviewAction = Literal["approve", "edit", "reject"]


class CreateBlogIn(BaseModel):
    topic: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=3, max_length=TOPIC_MAX_LENGTH)
    ]
    options: BlogOptions = Field(default_factory=BlogOptions)


class ReviewIn(BaseModel):
    """The author's verdict on the whole blog. `instructions` = the change request (edit) or
    the reason (reject); not needed to approve."""

    action: ReviewAction
    instructions: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=MAX_INSTRUCTION_CHARS)
    ] = ""

    @model_validator(mode="after")
    def _needs_instructions(self) -> "ReviewIn":
        if self.action != "approve" and not self.instructions:
            raise ValueError(f"Please say what to change ({self.action} needs instructions).")
        return self


class BlogSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    topic: str
    title: str
    status: BlogStatus
    updated_at: datetime


class BlogImageOut(BaseModel):
    section_index: int
    url: str
    alt_text: str


class BlogOut(BaseModel):
    """The full blog. The internal `draft` stays private: the UI renders `content_md`."""

    id: uuid.UUID
    topic: str
    title: str
    status: BlogStatus
    stage: str | None  # progress while researching/writing, e.g. "writing_sections:2/5"
    options: BlogOptions
    outline: Outline | None
    sources: list[Source]
    content_md: str  # image links in it are relative ("/media/blogs/..."), like `images[].url`
    images: list[BlogImageOut]
    revision_count: int
    edits_left: int
    error: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_blog(cls, blog: Blog, url_for: Callable[[str], str]) -> "BlogOut":
        """`url_for`: MediaStorage.url_for, turning a stored image key into its URL."""
        return cls(
            id=blog.id,
            topic=blog.topic,
            title=blog.title,
            status=blog.status,
            stage=blog.stage,
            options=blog.options,
            outline=blog.outline,
            sources=blog.sources,
            content_md=blog.content_md,
            images=[
                BlogImageOut(
                    section_index=i.section_index, url=url_for(i.storage_key), alt_text=i.alt_text
                )
                for i in blog.images
            ],
            revision_count=blog.revision_count,
            edits_left=max(0, MAX_EDIT_ROUNDS - blog.revision_count),
            error=blog.error,
            created_at=blog.created_at,
            updated_at=blog.updated_at,
        )
