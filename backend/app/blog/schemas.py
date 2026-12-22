"""The *loose* shapes the LLM fills in (structured output).

"The AI drafts loosely, code checks strictly": these classes have no hard limits, so one
extra section or a stray citation doesn't fail the whole (paid) LLM call. Code in
research.py then cleans a draft into the strict domain types (Outline, Source, ...).
JS parallel: parse with a lenient zod schema, normalise, then validate with the strict one.

The docstrings and Field descriptions are sent to the LLM as part of the JSON schema, so
they are instructions too.
"""

from pydantic import BaseModel, Field

from app.integrations.search import SearchTopic


class SearchQuery(BaseModel):
    text: str = Field(description="A focused web search query.")
    topic: SearchTopic = Field(
        default="general",
        description='"news" only for time-sensitive angles (latest releases, events); '
        'otherwise "general".',
    )


class SearchPlan(BaseModel):
    """Search queries that together cover the topic from different angles."""

    queries: list[SearchQuery] = Field(description="3 to 5 queries that don't overlap.")


class OutlineSectionDraft(BaseModel):
    heading: str
    key_points: list[str] = Field(default_factory=list, description="2 to 4 short points.")
    source_ids: list[int] = Field(
        default_factory=list, description="Numbers of the sources that back these points."
    )
    depth: str | None = Field(
        default="standard",
        description='"deep" for the core sections of the topic, "brief" for side notes, '
        'otherwise "standard".',
    )
    image_prompt: str | None = Field(
        default=None, description="Scene for an illustration, or null. No people, logos or text."
    )
    diagram_idea: str | None = Field(
        default=None, description="What a flowchart/comparison diagram would show, or null."
    )


class OutlineDraft(BaseModel):
    """A blog outline: a title and its sections in reading order."""

    title: str
    sections: list[OutlineSectionDraft]


class EditDraft(BaseModel):
    target: str = Field(
        description='The part to change: "intro", "conclusion", or "section N" with the '
        "section number shown."
    )
    instruction: str = Field(
        description="What to change in that part: specific and self-contained, keeping the "
        "author's intent."
    )


class EditPlanDraft(BaseModel):
    """The parts of the blog to rewrite so that the author's change request is carried out."""

    edits: list[EditDraft] = Field(default_factory=list)
    new_title: str | None = Field(
        default=None, description="Only if the author asked for a new title; otherwise null."
    )
