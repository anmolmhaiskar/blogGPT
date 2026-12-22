"""The research graph: topic → search queries → parallel web searches → numbered sources → outline.

    START → plan_queries ──Send xN──→ search (parallel) ──→ merge_sources → make_outline → END

- plan_queries / make_outline ask the LLM for *loose* drafts (app/blog/schemas.py).
- search runs once per query, in parallel (LangGraph `Send`); results are combined by the
  `hits` reducer in app/blog/state.py.
- merge_sources is pure code: de-duplicate, rank, number. No AI needed for counting.
- Code cleans every LLM draft into the strict domain types ("AI drafts loosely, code checks
  strictly").

The graph is a pure function of (topic, options) → (sources, outline). It saves nothing:
the background runner (Step 6) stores the result and updates the blog's status.
See docs/BLOG_AGENT_DESIGN.md for the diagrams.
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Send

from app.blog import prompts
from app.blog.deps import ResearchDeps
from app.blog.domain import (
    BLOG_TITLE_MAX_LENGTH,
    BlogOptions,
    Depth,
    Outline,
    OutlineSection,
    Source,
    section_range,
)
from app.blog.llm import ask_structured
from app.blog.schemas import OutlineDraft, SearchPlan, SearchQuery
from app.blog.state import ResearchState, SearchHit, SearchTask
from app.integrations.search import SEARCH_TIMEOUT_SECONDS, clean_snippet

logger = logging.getLogger(__name__)

# Node names (also used to report progress).
PLAN_NODE = "plan_queries"
SEARCH_NODE = "search"
MERGE_NODE = "merge_sources"
OUTLINE_NODE = "make_outline"

# Stage names shown to the user (saved to blogs.stage in Step 6).
STAGE_PLANNING = "planning"
STAGE_SEARCHING = "searching"
STAGE_OUTLINING = "outlining"

MAX_QUERIES = 5
MAX_QUERY_CHARS = 200
MAX_IMAGES = 4
_DEPTHS: tuple[Depth, ...] = ("brief", "standard", "deep")
_TRACKING_PARAMS = ("utm_", "gclid", "fbclid", "mc_cid", "mc_eid")

OnStage = Callable[[str], Awaitable[None]]
ResearchGraph = CompiledStateGraph[Any, Any, Any, Any]


class ResearchError(Exception):
    """Research failed. `str(error)` is safe to show the user; details are in the logs."""


@dataclass(frozen=True, slots=True)
class ResearchResult:
    sources: list[Source]
    outline: Outline
    queries: list[SearchQuery]
    failed_queries: list[str]


# ---------------------------------------------------------------------------
# Pure helpers (no I/O): easy to unit-test
# ---------------------------------------------------------------------------


def clean_queries(plan: SearchPlan, topic: str) -> list[SearchQuery]:
    """Trim, drop blanks and duplicates, cap at MAX_QUERIES. Falls back to the topic itself."""
    seen: set[str] = set()
    queries: list[SearchQuery] = []
    for query in plan.queries:
        text = " ".join(query.text.split())[:MAX_QUERY_CHARS]
        if text and text.lower() not in seen:
            seen.add(text.lower())
            queries.append(SearchQuery(text=text, topic=query.topic))
    return queries[:MAX_QUERIES] or [SearchQuery(text=topic[:MAX_QUERY_CHARS])]


def normalize_url(url: str) -> str:
    """A key for spotting the same page twice: lowercase host, no www/tracking/fragment/slash."""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    query = urlencode(
        [(k, v) for k, v in parse_qsl(parts.query) if not k.lower().startswith(_TRACKING_PARAMS)]
    )
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), host, path, query, ""))


def merge_hits(hits: list[SearchHit], max_sources: int) -> list[Source]:
    """De-duplicate by URL (keep the best score), rank by score, keep the top N, number 1..N."""
    best: dict[str, SearchHit] = {}
    for hit in hits:
        if not hit["url"].lower().startswith(("http://", "https://")):
            continue
        key = normalize_url(hit["url"])
        if key not in best or hit["score"] > best[key]["score"]:
            best[key] = hit
    ranked = sorted(best.values(), key=lambda h: h["score"], reverse=True)[:max_sources]
    return [
        Source(id=number, title=hit["title"], url=hit["url"], snippet=hit["snippet"])
        for number, hit in enumerate(ranked, start=1)
    ]


def clean_outline(
    draft: OutlineDraft, options: BlogOptions, sources: list[Source], topic: str
) -> Outline:
    """Turn the LLM's loose draft into a strict Outline. Code enforces the rules, not the AI.

    Section count: the topic decides. Fewer than the range's minimum is kept (a small topic
    shouldn't be padded); more than its maximum is cut (sections would get too thin).
    """
    valid_ids = {s.id for s in sources}
    images_left = MAX_IMAGES if options.images else 0
    _, max_sections = section_range(options)
    sections: list[OutlineSection] = []
    for draft_section in draft.sections:
        if len(sections) == max_sections:
            break
        heading = " ".join(draft_section.heading.split())[:200]
        if not heading:
            continue
        image_prompt = (draft_section.image_prompt or "").strip() or None
        if image_prompt and images_left > 0:
            images_left -= 1
        else:
            image_prompt = None
        diagram_idea = (draft_section.diagram_idea or "").strip() or None
        depth_text = (draft_section.depth or "").strip().lower()
        depth: Depth = next((d for d in _DEPTHS if d == depth_text), "standard")
        sections.append(
            OutlineSection(
                heading=heading,
                key_points=[p.strip() for p in draft_section.key_points if p.strip()],
                # dict.fromkeys: de-duplicate but keep the order.
                source_ids=list(
                    dict.fromkeys(i for i in draft_section.source_ids if i in valid_ids)
                ),
                depth=depth,
                image_prompt=image_prompt,
                diagram_idea=diagram_idea if options.diagrams else None,
            )
        )
    if not sections:
        raise ResearchError("The AI returned an empty outline. Please try again.")
    title = " ".join(draft.title.split())[:BLOG_TITLE_MAX_LENGTH] or topic[:BLOG_TITLE_MAX_LENGTH]
    return Outline(title=title, sections=sections)


def format_sources(sources: list[Source]) -> str:
    return "\n\n".join(f"[{s.id}] {s.title}\nURL: {s.url}\n{s.snippet}" for s in sources)


def _keywords(options: BlogOptions) -> str:
    return ", ".join(options.keywords) or "none"


def planner_messages(topic: str, options: BlogOptions, today: str) -> list[BaseMessage]:
    return [
        SystemMessage(prompts.QUERY_PLANNER_SYSTEM.format(today=today)),
        HumanMessage(
            prompts.QUERY_PLANNER_USER.format(
                topic=topic,
                audience=options.audience,
                tone=options.tone,
                keywords=_keywords(options),
            )
        ),
    ]


def outliner_messages(topic: str, options: BlogOptions, sources: list[Source]) -> list[BaseMessage]:
    image_rule = (
        prompts.IMAGE_RULE_ON.format(max_images=MAX_IMAGES)
        if options.images
        else prompts.IMAGE_RULE_OFF
    )
    diagram_rule = prompts.DIAGRAM_RULE_ON if options.diagrams else prompts.DIAGRAM_RULE_OFF
    low, high = section_range(options)
    section_rule = (
        prompts.SECTION_RULE_LISTICLE if options.format == "listicle" else prompts.SECTION_RULE
    ).format(low=low, high=high)
    return [
        SystemMessage(
            prompts.OUTLINER_SYSTEM.format(
                section_rule=section_rule,
                format_rule=prompts.FORMAT_RULES[options.format],
                image_rule=image_rule,
                diagram_rule=diagram_rule,
            )
        ),
        HumanMessage(
            prompts.OUTLINER_USER.format(
                topic=topic,
                audience=options.audience,
                tone=options.tone,
                keywords=_keywords(options),
                sources=format_sources(sources),
            )
        ),
    ]


# ---------------------------------------------------------------------------
# The graph
# ---------------------------------------------------------------------------


def build_research_graph(deps: ResearchDeps) -> ResearchGraph:
    """Wire the nodes together. Nodes are closures over `deps` (real or fake)."""

    async def plan_queries(state: ResearchState) -> ResearchState:
        today = datetime.now(UTC).date().isoformat()
        messages = planner_messages(state["topic"], state["options"], today)
        plan = await ask_structured(
            deps.llm, SearchPlan, messages, "plan the research", error=ResearchError
        )
        queries = clean_queries(plan, state["topic"])
        logger.info("blog research: %d queries planned", len(queries))
        return {"queries": queries}

    def dispatch_searches(state: ResearchState) -> list[Send]:
        # Fan-out: one `search` branch per query, run in parallel. The number of branches
        # is decided now, at run time. JS parallel: Promise.all(queries.map(search)).
        return [Send(SEARCH_NODE, SearchTask(query=q)) for q in state["queries"]]

    async def search(task: SearchTask) -> ResearchState:
        query = task["query"]
        try:
            response = await deps.search.search(
                query.text,
                topic=query.topic,
                max_results=deps.results_per_query,
                timeout=SEARCH_TIMEOUT_SECONDS,
            )
        except Exception:
            # One failed search must not sink the others: record it and carry on.
            logger.exception("blog research: search failed")
            return {"failed_queries": [query.text]}
        hits: list[SearchHit] = [
            SearchHit(
                query=query.text,
                title=str(r.get("title") or "Untitled").strip(),
                url=str(r.get("url") or "").strip(),
                snippet=clean_snippet(r.get("content")),
                score=float(r.get("score") or 0.0),
            )
            for r in response.get("results") or []
            if r.get("url")
        ]
        return {"hits": hits}

    def merge_sources(state: ResearchState) -> ResearchState:
        sources = merge_hits(state.get("hits", []), deps.max_sources)
        logger.info(
            "blog research: %d hits -> %d sources (%d searches failed)",
            len(state.get("hits", [])),
            len(sources),
            len(state.get("failed_queries", [])),
        )
        if not sources:
            # Writing an outline without research would mean made-up facts: stop here.
            raise ResearchError("No sources found for this topic. Try rephrasing it.")
        return {"sources": sources}

    async def make_outline(state: ResearchState) -> ResearchState:
        messages = outliner_messages(state["topic"], state["options"], state["sources"])
        draft = await ask_structured(
            deps.llm, OutlineDraft, messages, "write the outline", error=ResearchError
        )
        outline = clean_outline(draft, state["options"], state["sources"], state["topic"])
        return {"outline": outline}

    graph = StateGraph(ResearchState)
    graph.add_node(PLAN_NODE, plan_queries)
    # `search` gets a small SearchTask from Send, not the whole state: tell LangGraph so.
    graph.add_node(SEARCH_NODE, search, input_schema=SearchTask)  # type: ignore[arg-type]
    graph.add_node(MERGE_NODE, merge_sources)
    graph.add_node(OUTLINE_NODE, make_outline)
    graph.add_edge(START, PLAN_NODE)
    graph.add_conditional_edges(PLAN_NODE, dispatch_searches, [SEARCH_NODE])
    # merge_sources waits for every parallel search branch to finish.
    graph.add_edge(SEARCH_NODE, MERGE_NODE)
    graph.add_edge(MERGE_NODE, OUTLINE_NODE)
    graph.add_edge(OUTLINE_NODE, END)
    return graph.compile()


# What the user sees next, after each node finishes.
_NEXT_STAGE = {PLAN_NODE: STAGE_SEARCHING, MERGE_NODE: STAGE_OUTLINING}


async def run_research(
    deps: ResearchDeps,
    topic: str,
    options: BlogOptions,
    *,
    on_stage: OnStage | None = None,
) -> ResearchResult:
    """Run the research graph. `on_stage` is told "planning" → "searching" → "outlining".

    Raises ResearchError (with a message safe to show the user) if research fails.
    """

    async def report(stage: str) -> None:
        if on_stage is not None:
            await on_stage(stage)

    graph = build_research_graph(deps)
    state: dict[str, Any] = {}
    await report(STAGE_PLANNING)
    try:
        # "updates": which node just finished (for progress); "values": the full state.
        async for mode, chunk in graph.astream(
            {"topic": topic, "options": options},
            stream_mode=["updates", "values"],
        ):
            if mode == "values":
                state = cast(dict[str, Any], chunk)
                continue
            for node in chunk:
                if node in _NEXT_STAGE:
                    await report(_NEXT_STAGE[node])
    except ResearchError:
        raise
    except Exception as exc:
        logger.exception("blog research: unexpected failure")
        raise ResearchError("Research failed unexpectedly. Please try again.") from exc

    return ResearchResult(
        sources=state["sources"],
        outline=state["outline"],
        queries=state["queries"],
        failed_queries=state.get("failed_queries", []),
    )
