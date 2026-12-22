"""LangGraph state for the blog graphs (research and section writing).

The state is one dict that flows through the graph. Each node returns a *partial* dict,
and LangGraph merges it in. By default a returned key REPLACES the old value; a key marked
`Annotated[list[...], operator.add]` is ADDED to instead. That's how the parallel searches
combine their results instead of overwriting each other.
JS parallel: a Redux reducer `(prev, next) => [...prev, ...next]`.
"""

import operator
from typing import Annotated, TypedDict

from app.blog.domain import BlogOptions, Outline, Source, WrittenSection
from app.blog.schemas import SearchQuery


class SearchHit(TypedDict):
    """One raw search result, before de-duplication and numbering."""

    query: str
    title: str
    url: str
    snippet: str
    score: float


class ResearchState(TypedDict, total=False):
    topic: str
    options: BlogOptions
    queries: list[SearchQuery]
    hits: Annotated[list[SearchHit], operator.add]  # reducer: parallel searches add to it
    failed_queries: Annotated[list[str], operator.add]  # reducer
    sources: list[Source]
    outline: Outline


class SearchTask(TypedDict):
    """What `Send` hands to one `search` branch (its own small input, not the full state)."""

    query: SearchQuery


# ---------------------------------------------------------------------------
# Writing graph (app/blog/writing.py)
# ---------------------------------------------------------------------------


class IndexedSection(TypedDict):
    index: int  # position in the outline; parallel writers finish in any order
    section: WrittenSection


class WritingState(TypedDict, total=False):
    section_count: int
    written: Annotated[list[IndexedSection], operator.add]  # reducer: parallel writers add


class SectionTask(TypedDict):
    """What `Send` hands to one `write_section` branch."""

    index: int
