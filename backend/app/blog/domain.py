"""Plain blog types shared by every layer. No database or web imports here on purpose.

Two kinds of types:
- Pydantic models (BlogOptions, Outline, Source, Evaluation): nested data stored in JSON
  columns. Later the LLM fills in these same classes (structured output), so the AI's
  output and the database share one shape. JS parallel: one zod schema for both.
- Frozen dataclasses (Blog, BlogSummary, BlogImage): what the repository returns, like
  `Conversation` in app/domain.py. Nothing outside app/db sees a SQLAlchemy row.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

TOPIC_MAX_LENGTH = 300
BLOG_TITLE_MAX_LENGTH = 200
MAX_SECTIONS = 12  # hard cap, whatever the length (listicles and author edits can reach it)
MAX_KEYWORDS = 10

Length = Literal["short", "medium", "long"]
BlogFormat = Literal["explainer", "how_to", "listicle", "comparison", "opinion"]
Depth = Literal["brief", "standard", "deep"]

# The topic decides how many sections; the length caps it so no section gets too thin.
# (min is a hint for the AI, max is enforced by code.)
SECTION_RANGE: dict[Length, tuple[int, int]] = {
    "short": (2, 4),
    "medium": (3, 6),
    "long": (4, 9),
}
TARGET_WORDS: dict[Length, int] = {"short": 600, "medium": 1200, "long": 2000}


class BlogStatus(StrEnum):
    """Where a blog is in its life. See the state diagram in docs/BLOG_AGENT_DESIGN.md."""

    RESEARCHING = "researching"
    AWAITING_APPROVAL = "awaiting_approval"
    WRITING = "writing"
    AWAITING_REVIEW = "awaiting_review"  # the whole blog is written; the author reviews it
    EVALUATING = "evaluating"
    DONE = "done"
    FAILED = "failed"


# ---------------------------------------------------------------------------
# Pydantic value objects (stored as JSON)
# ---------------------------------------------------------------------------

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
Keyword = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
Score = Annotated[int, Field(ge=1, le=10)]


class BlogOptions(BaseModel):
    """What the user picks in the "New blog" form."""

    tone: ShortText = "friendly"
    audience: ShortText = "general readers"
    length: Length = "medium"
    format: BlogFormat = "explainer"
    keywords: list[Keyword] = Field(default_factory=list, max_length=MAX_KEYWORDS)
    creativity: Literal["precise", "balanced", "creative"] = "balanced"
    # Lean MVP: visuals and the evaluator come later, so they're off by default. The fields
    # stay so turning them on later needs no data migration.
    images: bool = False
    diagrams: bool = False
    citations: bool = True
    evaluate: bool = False


def section_range(options: BlogOptions) -> tuple[int, int]:
    """(min, max) sections. Listicles may follow a number in the topic, up to MAX_SECTIONS."""
    low, high = SECTION_RANGE[options.length]
    return (low, MAX_SECTIONS) if options.format == "listicle" else (low, high)


class Source(BaseModel):
    """One research result. `id` is the number used in citations: [1], [2], ..."""

    id: int = Field(ge=1)
    title: str
    url: str
    snippet: str = ""


class OutlineSection(BaseModel):
    heading: str = Field(min_length=1, max_length=200)
    key_points: list[str] = Field(default_factory=list)
    source_ids: list[int] = Field(default_factory=list)
    depth: Depth = "standard"  # how much of the word budget this section gets
    image_prompt: str | None = None
    diagram_idea: str | None = None


class Outline(BaseModel):
    title: str = Field(min_length=1, max_length=BLOG_TITLE_MAX_LENGTH)
    sections: list[OutlineSection] = Field(min_length=1, max_length=MAX_SECTIONS)


class WrittenSection(BaseModel):
    """One written section. `body` is Markdown with raw [n] citation markers (no heading)."""

    model_config = ConfigDict(frozen=True)

    heading: str
    body: str


class BlogDraft(BaseModel):
    """The editable form of a written blog. The final Markdown is always built from it by code
    (app/blog/writing.py: assemble_markdown), so edits never have to parse Markdown back."""

    model_config = ConfigDict(frozen=True)

    title: str
    intro: str
    sections: list[WrittenSection]
    conclusion: str


class EvaluationFix(BaseModel):
    section_index: int = Field(ge=0)
    problem: str
    instruction: str


class Evaluation(BaseModel):
    """The stronger model's review. Each score is 1-10."""

    accuracy: Score
    structure: Score
    tone_fit: Score
    readability: Score
    seo: Score
    length_fit: Score
    overall: float = Field(ge=1, le=10)
    summary: str
    fixes: list[EvaluationFix] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# What the repository returns
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BlogImage:
    id: uuid.UUID
    blog_id: uuid.UUID
    section_index: int
    prompt: str
    alt_text: str
    storage_key: str  # where the file lives in MediaStorage, e.g. "blogs/<id>/<id>.png"
    created_at: datetime


@dataclass(frozen=True, slots=True)
class NewBlogImage:
    """An image row to save; the repository assigns id and created_at."""

    section_index: int
    prompt: str
    alt_text: str
    storage_key: str


@dataclass(frozen=True, slots=True)
class BlogSummary:
    """Small: for the blogs list. Never carries the (big) content."""

    id: uuid.UUID
    topic: str
    title: str
    status: BlogStatus
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class Blog:
    id: uuid.UUID
    topic: str
    title: str
    status: BlogStatus
    stage: str | None
    options: BlogOptions
    outline: Outline | None
    sources: list[Source]
    content_md: str
    evaluation: Evaluation | None
    revision_count: int
    error: str | None
    created_at: datetime
    updated_at: datetime
    images: list[BlogImage] = field(default_factory=list)
    # The editable form of the written blog (None until the first draft). content_md is
    # always assembled from it, so edits never parse Markdown back.
    draft: BlogDraft | None = None


class BlogPatch(TypedDict, total=False):
    """The fields `update_blog` may change; all optional. JS parallel: Partial<Blog>."""

    title: str
    status: BlogStatus
    stage: str | None
    outline: Outline | None
    sources: list[Source]
    content_md: str
    draft: BlogDraft | None
    evaluation: Evaluation | None
    revision_count: int
    error: str | None


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class BlogNotFoundError(LookupError):
    """Raised when a blog id doesn't exist."""


class BlogStateConflictError(Exception):
    """The blog isn't in the status the caller expected (e.g. approved twice)."""

    def __init__(self, blog_id: uuid.UUID, expected: BlogStatus, actual: BlogStatus) -> None:
        super().__init__(f"Blog {blog_id} is {actual.value!r}, expected {expected.value!r}")
        self.blog_id = blog_id
        self.expected = expected
        self.actual = actual
