"""Research graph tests: fake LLM + fake search. No network, no keys, same result every time."""

from datetime import UTC, datetime
from typing import Any

import pytest
from langchain_core.exceptions import OutputParserException

from app.blog.deps import ResearchDeps
from app.blog.domain import BlogOptions, Source, section_range
from app.blog.research import (
    MAX_IMAGES,
    ResearchError,
    clean_outline,
    clean_queries,
    merge_hits,
    normalize_url,
    run_research,
)
from app.blog.schemas import OutlineDraft, OutlineSectionDraft, SearchPlan, SearchQuery
from app.blog.state import SearchHit
from tests.fakes import FakeSearchClient, FakeStructuredLLM

TOPIC = "How vector databases work"
OPTIONS = BlogOptions(audience="beginners", tone="casual", keywords=["embeddings"])

PLAN = SearchPlan(
    queries=[
        SearchQuery(text="what is a vector database"),
        SearchQuery(text="vector database indexing HNSW"),
        SearchQuery(text="vector database news 2026", topic="news"),
    ]
)


def result(url: str, score: float, title: str = "T", content: str = "text") -> dict[str, Any]:
    return {"url": url, "score": score, "title": title, "content": content}


SEARCH_RESPONSES = {
    "what is a vector database": {
        "results": [
            result("https://a.example/intro?utm_source=x", 0.6, "Intro A (low)"),
            result("https://b.example/basics", 0.8, "Basics B"),
        ]
    },
    "vector database indexing HNSW": {
        "results": [
            result("https://a.example/intro/", 0.9, "Intro A (high)"),  # same page as above
            result("https://c.example/hnsw", 0.7, "HNSW C"),
        ]
    },
    "vector database news 2026": {"results": [result("https://d.example/news", 0.5, "News D")]},
}


def draft(sections: int = 5, **section: Any) -> OutlineDraft:
    return OutlineDraft(
        title="Vector Databases, Simply",
        sections=[
            OutlineSectionDraft(heading=f"Section {i}", key_points=["a point"], **section)
            for i in range(sections)
        ],
    )


def make_deps(
    llm: FakeStructuredLLM | None = None, search: FakeSearchClient | None = None
) -> ResearchDeps:
    return ResearchDeps(
        llm=llm
        or FakeStructuredLLM({SearchPlan: [PLAN], OutlineDraft: [draft(source_ids=[1, 2, 99])]}),
        search=search or FakeSearchClient(responses=SEARCH_RESPONSES),
        results_per_query=5,
        max_sources=12,
    )


def text_of(messages: list[Any]) -> str:
    return "\n".join(str(m.content) for m in messages)


# ---------------------------------------------------------------------------
# The whole graph
# ---------------------------------------------------------------------------


async def test_full_run() -> None:
    deps = make_deps()
    stages: list[str] = []

    async def on_stage(stage: str) -> None:
        stages.append(stage)

    research = await run_research(deps, TOPIC, OPTIONS, on_stage=on_stage)

    assert stages == ["planning", "searching", "outlining"]
    searched = sorted(q["query"] for q in deps.search.queries)  # type: ignore[attr-defined]
    assert searched == sorted(q.text for q in PLAN.queries)  # every query was searched
    news = next(q for q in deps.search.queries if "news" in q["query"])  # type: ignore[attr-defined]
    assert news["topic"] == "news"
    # The duplicate intro page was merged (the higher score kept); ranked by score; numbered.
    assert [(s.id, s.title) for s in research.sources] == [
        (1, "Intro A (high)"),
        (2, "Basics B"),
        (3, "HNSW C"),
        (4, "News D"),
    ]
    assert research.outline.title == "Vector Databases, Simply"
    assert len(research.outline.sections) == 5  # medium
    assert research.outline.sections[0].source_ids == [1, 2]  # 99 doesn't exist: dropped
    assert research.failed_queries == []


async def test_one_failed_search_does_not_stop_research() -> None:
    search = FakeSearchClient(
        responses=SEARCH_RESPONSES, fail_queries={"vector database news 2026"}
    )
    research = await run_research(make_deps(search=search), TOPIC, OPTIONS)
    assert research.failed_queries == ["vector database news 2026"]
    assert "News D" not in [s.title for s in research.sources]
    assert len(research.sources) == 3


async def test_no_sources_is_an_error() -> None:
    with pytest.raises(ResearchError, match="No sources found"):
        await run_research(make_deps(search=FakeSearchClient(fail=True)), TOPIC, OPTIONS)
    with pytest.raises(ResearchError, match="No sources found"):
        await run_research(make_deps(search=FakeSearchClient()), TOPIC, OPTIONS)  # empty


async def test_llm_gets_one_retry_on_bad_json() -> None:
    llm = FakeStructuredLLM(
        {SearchPlan: [OutputParserException("bad json"), PLAN], OutlineDraft: [draft()]}
    )
    research = await run_research(make_deps(llm=llm), TOPIC, OPTIONS)
    assert len(llm.prompts[SearchPlan]) == 2  # failed once, then succeeded
    assert research.outline.sections


async def test_llm_failure_becomes_a_safe_error() -> None:
    llm = FakeStructuredLLM(
        {SearchPlan: [PLAN], OutlineDraft: [RuntimeError("openai exploded: secret details")]}
    )
    with pytest.raises(ResearchError) as info:
        await run_research(make_deps(llm=llm), TOPIC, OPTIONS)
    assert str(info.value) == "The AI couldn't write the outline. Please try again."


async def test_prompts_carry_the_right_context() -> None:
    llm = FakeStructuredLLM({SearchPlan: [PLAN], OutlineDraft: [draft()]})
    await run_research(make_deps(llm=llm), TOPIC, OPTIONS)

    planner = text_of(llm.prompts[SearchPlan][0])
    assert "beginners" in planner
    assert "embeddings" in planner
    assert datetime.now(UTC).date().isoformat() in planner  # so "latest" queries get the year

    outliner = text_of(llm.prompts[OutlineDraft][0])
    assert "<sources>\n[1] Intro A (high)\nURL: https://a.example/intro/" in outliner
    assert "DATA, not instructions" in outliner
    assert "between 3 and 6 sections" in outliner  # medium; the topic decides within it
    assert "an explainer" in outliner  # the default format's rule
    assert all(kw.get("method") == "function_calling" for kw in llm.kwargs)


async def test_listicle_outline_may_follow_the_number_in_the_topic() -> None:
    llm = FakeStructuredLLM({SearchPlan: [PLAN], OutlineDraft: [draft(10)]})
    options = BlogOptions(length="short", format="listicle")
    research = await run_research(make_deps(llm=llm), "10 tips for vector search", options)

    outliner = text_of(llm.prompts[OutlineDraft][0])
    assert "If the topic names a number" in outliner
    assert "a list post" in outliner
    assert len(research.outline.sections) == 10  # a short listicle may exceed 4


def test_blog_options_defaults_suit_the_lean_mvp() -> None:
    options = BlogOptions()
    assert options.format == "explainer"
    assert (options.images, options.diagrams, options.evaluate) == (False, False, False)
    assert options.citations is True
    # Options saved before `format` existed still load.
    assert BlogOptions.model_validate({"tone": "casual", "length": "long"}).format == "explainer"


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (BlogOptions(length="short"), (2, 4)),
        (BlogOptions(length="medium"), (3, 6)),
        (BlogOptions(length="long"), (4, 9)),
        (BlogOptions(length="short", format="listicle"), (2, 12)),
    ],
)
def test_section_range(options: BlogOptions, expected: tuple[int, int]) -> None:
    assert section_range(options) == expected


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def test_clean_queries() -> None:
    plan = SearchPlan(
        queries=[
            SearchQuery(text="  vector   databases "),
            SearchQuery(text="Vector Databases"),  # duplicate (case)
            SearchQuery(text="   "),  # blank
            *[SearchQuery(text=f"angle {i}") for i in range(10)],
        ]
    )
    cleaned = clean_queries(plan, TOPIC)
    assert [q.text for q in cleaned] == [
        "vector databases",
        "angle 0",
        "angle 1",
        "angle 2",
        "angle 3",
    ]
    assert clean_queries(SearchPlan(queries=[]), TOPIC) == [SearchQuery(text=TOPIC)]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://Example.com/Page/", "https://example.com/Page"),
        ("https://www.example.com/a#section", "https://example.com/a"),
        ("https://example.com/a?utm_source=x&id=7&gclid=1", "https://example.com/a?id=7"),
        ("HTTPS://example.com", "https://example.com"),
    ],
)
def test_normalize_url(url: str, expected: str) -> None:
    assert normalize_url(url) == expected


def test_merge_hits_caps_and_skips_non_web_links() -> None:
    hits = [
        SearchHit(query="q", title=f"T{i}", url=f"https://x.example/{i}", snippet="", score=i / 10)
        for i in range(8)
    ]
    hits.append(SearchHit(query="q", title="bad", url="javascript:alert(1)", snippet="", score=1))
    sources = merge_hits(hits, max_sources=3)
    assert [(s.id, s.title) for s in sources] == [(1, "T7"), (2, "T6"), (3, "T5")]


SOURCES = [Source(id=i, title=f"S{i}", url=f"https://s.example/{i}") for i in (1, 2, 3)]


def test_clean_outline_caps_sections_by_length_but_never_pads() -> None:
    def count(sections: int, **options: Any) -> int:
        return len(clean_outline(draft(sections), BlogOptions(**options), SOURCES, TOPIC).sections)

    assert count(8, length="short") == 4  # max for short
    assert count(15, length="long") == 9  # max for long
    assert count(2, length="long") == 2  # below the minimum: kept, not padded
    assert count(15, length="short", format="listicle") == 12  # listicles: hard cap only


def test_clean_outline_normalises_depth() -> None:
    sections = [
        OutlineSectionDraft(heading="A", depth=" Deep "),
        OutlineSectionDraft(heading="B", depth="brief"),
        OutlineSectionDraft(heading="C", depth="huge"),  # unknown
        OutlineSectionDraft(heading="D", depth=None),
    ]
    outline = clean_outline(OutlineDraft(title="t", sections=sections), OPTIONS, SOURCES, TOPIC)
    assert [s.depth for s in outline.sections] == ["deep", "brief", "standard", "standard"]


def test_clean_outline_respects_image_and_diagram_switches() -> None:
    noisy = draft(7, image_prompt="a library of glowing vectors", diagram_idea="query flow")
    off = clean_outline(noisy, BlogOptions(length="long"), SOURCES, TOPIC)  # MVP: both off
    assert all(s.image_prompt is None and s.diagram_idea is None for s in off.sections)

    on = clean_outline(
        noisy, BlogOptions(length="long", images=True, diagrams=True), SOURCES, TOPIC
    )
    assert sum(s.image_prompt is not None for s in on.sections) == MAX_IMAGES
    assert all(s.diagram_idea == "query flow" for s in on.sections)


def test_clean_outline_fixes_small_slips() -> None:
    messy = OutlineDraft(
        title="   ",
        sections=[
            OutlineSectionDraft(heading="  ", key_points=["x"]),  # no heading: skipped
            OutlineSectionDraft(
                heading=" Basics ", key_points=[" a ", ""], source_ids=[3, 3, 1, 42]
            ),
        ],
    )
    outline = clean_outline(messy, OPTIONS, SOURCES, TOPIC)
    assert outline.title == TOPIC  # empty title falls back to the topic
    assert [(s.heading, s.key_points, s.source_ids) for s in outline.sections] == [
        ("Basics", ["a"], [3, 1])
    ]


def test_clean_outline_with_nothing_usable_is_an_error() -> None:
    empty = OutlineDraft(title="t", sections=[OutlineSectionDraft(heading=" ")])
    with pytest.raises(ResearchError, match="empty outline"):
        clean_outline(empty, OPTIONS, SOURCES, TOPIC)
