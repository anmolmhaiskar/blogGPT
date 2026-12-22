"""Writing a blog from an approved outline, and revising it from the author's review.

    write_draft:   sections (in parallel) → intro + conclusion (from the written sections)
    revise_draft:  author's instructions → which parts to change → rewrite only those
    assemble_markdown: BlogDraft → final Markdown (pure code: headings, citations, references,
                       and [[IMAGE: ...]] markers swapped for the generated pictures)

Lean MVP flow (see docs/BLOG_AGENT_DESIGN.md):

    approved outline → write_draft → author reviews the WHOLE blog
        approve → done
        edit    → revise_draft(instructions) → review again
        reject  → write_draft(guidance=reason) → review again

Principles, same as research.py:
- The AI only writes prose. Code adds every heading, links citations and builds References,
  so the structure always matches the approved outline.
- Each section writer sees only its own sources, so it can only cite what it was given.
- Nothing here touches the DB; the runner (Step 4) saves the draft and the Markdown.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Send

from app.blog import prompts
from app.blog.deps import TEMPERATURE_BY_CREATIVITY, WritingDeps
from app.blog.domain import (
    BLOG_TITLE_MAX_LENGTH,
    TARGET_WORDS,
    BlogDraft,
    BlogOptions,
    Depth,
    Outline,
    Source,
    WrittenSection,
)
from app.blog.llm import ask_structured
from app.blog.research import format_sources
from app.blog.schemas import EditPlanDraft
from app.blog.state import IndexedSection, SectionTask, WritingState

logger = logging.getLogger(__name__)

SECTION_NODE = "write_section"

# Stage names shown to the user (saved to blogs.stage in Step 4).
STAGE_WRITING_SECTIONS = "writing_sections"
STAGE_WRITING_FRAME = "writing_intro_conclusion"
STAGE_PLANNING_EDITS = "planning_edits"
STAGE_REVISING = "revising"

# Edit targets: "s0".."sN" for sections, plus these two.
INTRO = "intro"
CONCLUSION = "conclusion"

# Word budget: sections share 85% (by depth), the intro and conclusion get the rest.
SECTIONS_SHARE = 0.85
INTRO_SHARE = 0.08
CONCLUSION_SHARE = 0.07
DEPTH_WEIGHT: dict[Depth, int] = {"brief": 1, "standard": 2, "deep": 3}
MIN_SECTION_WORDS = 80

MAX_INSTRUCTION_CHARS = 2000  # the author's whole edit request / reject reason
MAX_EDIT_CHARS = 1000  # one part's instruction, after planning
MAX_EDIT_ROUNDS = 5  # enforced by the runner (Step 4) with blogs.revision_count
FRAME_PREVIEW_CHARS = 1000  # how much of each section the intro/conclusion writer sees
PLAN_PREVIEW_CHARS = 200  # how much of each part the edit planner sees

OnStage = Callable[[str], Awaitable[None]]
OnSectionDone = Callable[[int, WrittenSection], Awaitable[None]]
SectionsGraph = CompiledStateGraph[Any, Any, Any, Any]


class WritingError(Exception):
    """Writing failed. `str(error)` is safe to show the user; details are in the logs."""


@dataclass(frozen=True, slots=True)
class WritingContext:
    """Everything the writers need, approved before writing starts."""

    topic: str
    options: BlogOptions
    outline: Outline
    sources: list[Source]


@dataclass(frozen=True, slots=True)
class WordTargets:
    sections: list[int]  # one per outline section
    intro: int
    conclusion: int


@dataclass(frozen=True, slots=True)
class Assembled:
    content_md: str
    word_count: int


@dataclass(frozen=True, slots=True)
class ImageRef:
    """A generated picture to show in place of a section's [[IMAGE: ...]] marker."""

    url: str
    alt: str


@dataclass(frozen=True, slots=True)
class EditPlan:
    """A cleaned edit plan: target ("s0", "intro", "conclusion") → instruction."""

    edits: dict[str, str]
    new_title: str | None


# ---------------------------------------------------------------------------
# Pure helpers (no I/O): easy to unit-test
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_WRAPPED_RE = re.compile(r"^```(?:markdown|md)?[ \t]*\n(.*)\n```$", re.DOTALL | re.IGNORECASE)
_BIG_HEADING_RE = re.compile(r"^#{1,2}(?=\s)")
_INLINE_CODE_RE = re.compile(r"(`[^`\n]*`)")
# A citation marker: [2] or [1, 3]. Not part of a link ([2](url)) or an already linked [[2]].
_MARKER_RE = re.compile(r"(?P<pre>[ \t]*)(?<!\[)\[(?P<ids>\d+(?:\s*,\s*\d+)*)\](?!\()")
_WORD_RE = re.compile(r"\w+(?:['\u2019-]\w+)*")  # it's and well-known count as one word
_NUMBER_RE = re.compile(r"\d+")
# Where a picture goes: [[IMAGE: what it shows]]. The writer places it; code swaps it.
_IMAGE_RE = re.compile(r"\[\[\s*IMAGE\s*:\s*(?P<desc>[^\]\n]*?)\s*\]\]", re.IGNORECASE)
MAX_IMAGE_DESCRIPTION = 300


def _round10(value: float) -> int:
    return max(10, round(value / 10) * 10)


def word_targets(options: BlogOptions, depths: Sequence[Depth]) -> WordTargets:
    """Split the length's word target: sections by depth weight (brief 1 : standard 2 : deep 3)."""
    total = TARGET_WORDS[options.length]
    weights = [DEPTH_WEIGHT[d] for d in depths]
    weight_sum = sum(weights) or 1
    budget = total * SECTIONS_SHARE
    return WordTargets(
        sections=[max(MIN_SECTION_WORDS, _round10(budget * w / weight_sum)) for w in weights],
        intro=_round10(total * INTRO_SHARE),
        conclusion=_round10(total * CONCLUSION_SHARE),
    )


def _map_prose(text: str, fn: Callable[[str], str]) -> str:
    """Apply `fn` to the prose only: never inside ``` code blocks or `inline code`."""
    out: list[str] = []
    in_fence = False
    for line in text.split("\n"):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            out.append(line)
        elif in_fence:
            out.append(line)
        else:
            parts = _INLINE_CODE_RE.split(line)  # odd indexes are the `code` spans
            out.append("".join(p if i % 2 else fn(p) for i, p in enumerate(parts)))
    return "\n".join(out)


def _plain(text: str) -> str:
    return re.sub(r"[#*_`]", "", text).strip().rstrip(":").strip().lower()


def clean_body(text: str, heading: str | None = None, *, strip_citations: bool = False) -> str:
    """Tidy one writer's output so it fits under a heading that code adds.

    - unwrap a reply wrapped in ```markdown ... ```
    - drop a first line that just repeats the heading
    - demote # and ## to ### (only code writes those levels), except inside code blocks
    - collapse runs of blank lines
    - strip_citations: remove [n] markers (intro and conclusion don't cite)
    """
    text = text.replace("\r\n", "\n").strip()
    wrapped = _WRAPPED_RE.match(text)
    if wrapped:
        text = wrapped.group(1).strip()
    lines = text.split("\n")
    if lines and heading is not None and _plain(lines[0]) == _plain(heading):
        lines = lines[1:]

    out: list[str] = []
    in_fence = False
    blank_run = 0
    for line in lines:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            blank_run = 0
            out.append(line)
        elif in_fence:
            out.append(line)
        elif not line.strip():
            blank_run += 1
            if blank_run == 1:
                out.append("")
        else:
            blank_run = 0
            out.append(_BIG_HEADING_RE.sub("###", line.rstrip()))
    cleaned = "\n".join(out).strip()
    if strip_citations:
        cleaned = _map_prose(cleaned, lambda prose: _MARKER_RE.sub("", prose))
    return cleaned


def _link_target(url: str) -> str:
    # <...> lets a URL with spaces or parentheses sit safely inside (...).
    return f"<{url}>" if re.search(r"[\s()]", url) else url


def link_citations(
    text: str, sources: dict[int, Source], *, citations: bool = True
) -> tuple[str, list[int]]:
    """[2] → [[2]](url); [1, 3] → two links. Unknown numbers are removed (a citation must point
    at a real source). Returns the text and the cited ids in order of first use.
    With citations off, every marker is removed."""
    cited: list[int] = []

    def replace(match: re.Match[str]) -> str:
        if not citations:
            return ""
        ids = [int(i) for i in re.split(r"\s*,\s*", match["ids"])]
        known = [i for i in dict.fromkeys(ids) if i in sources]
        if not known:
            return ""
        cited.extend(i for i in known if i not in cited)
        links = "".join(f"[[{i}]]({_link_target(sources[i].url)})" for i in known)
        return match["pre"] + links

    linked = _map_prose(text, lambda prose: _MARKER_RE.sub(replace, prose))
    return linked, cited


def _escape_title(title: str) -> str:
    title = " ".join(title.split()) or "Untitled"
    for char in ("\\", "[", "]", "|"):
        title = title.replace(char, "\\" + char)
    return title


# ---- image markers ----


def image_marker(description: str) -> str:
    return f"[[IMAGE: {_one_line(description, MAX_IMAGE_DESCRIPTION)}]]"


def _one_line(text: str, limit: int) -> str:
    return " ".join(text.split())[:limit].strip()


def find_image_marker(text: str) -> str | None:
    """The description in the first [[IMAGE: ...]] marker (outside code), or None."""
    found: list[str] = []

    def grab(prose: str) -> str:
        found.extend(m["desc"] for m in _IMAGE_RE.finditer(prose))
        return prose

    _map_prose(text, grab)
    return next((d for d in (_one_line(f, MAX_IMAGE_DESCRIPTION) for f in found) if d), None)


def normalize_image_marker(body: str, *, wanted: bool, fallback: str | None = None) -> str:
    """Make a section body hold exactly one marker on its own line (wanted) or none.

    The writer's spot wins: the marker moves to the end of the paragraph it was written in.
    If the writer forgot it, it goes after the first paragraph, described by `fallback`.
    Markers inside code blocks are left alone (they're code, not markers).
    """
    description = find_image_marker(body) or (_one_line(fallback or "", MAX_IMAGE_DESCRIPTION))
    lines: list[str] = []
    insert_at: int | None = None
    inline = False  # written inside a paragraph (not on its own line)
    in_fence = False
    for line in body.split("\n"):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
        elif not in_fence and _IMAGE_RE.search(line):
            rest = _IMAGE_RE.sub("", line).rstrip()
            if insert_at is None:
                inline = bool(rest.strip())
            if rest.strip():
                lines.append(rest)
            if insert_at is None:
                insert_at = len(lines)
            continue
        lines.append(line)

    if not (wanted and description):
        return _tidy_blank_lines(lines)
    if insert_at is None:  # writer forgot: after the first paragraph
        insert_at = _end_of_paragraph(lines, 0)
    elif inline:  # never split the paragraph it was written in
        insert_at = _end_of_paragraph(lines, max(0, insert_at - 1))
    lines[insert_at:insert_at] = ["", image_marker(description), ""]
    return _tidy_blank_lines(lines)


def _end_of_paragraph(lines: list[str], start: int) -> int:
    """Index just after the paragraph that contains (or follows) line `start`."""
    i = start
    while i < len(lines) and not lines[i].strip():
        i += 1
    in_fence = False
    while i < len(lines):
        if _FENCE_RE.match(lines[i]):
            in_fence = not in_fence
        elif not in_fence and not lines[i].strip():
            return i
        i += 1
    return len(lines)


def _tidy_blank_lines(lines: list[str]) -> str:
    out: list[str] = []
    in_fence = False
    for line in lines:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
        elif not in_fence and not line.strip() and (not out or not out[-1].strip()):
            continue
        out.append(line)
    return "\n".join(out).strip()


def paragraph_before_marker(body: str, limit: int = 400) -> str:
    """The prose just before the marker: what the picture has to match."""
    before = _IMAGE_RE.split(body, maxsplit=1)[0]
    paragraphs = [p for p in re.split(r"\n\s*\n", before) if p.strip()]
    text = paragraphs[-1] if paragraphs else ""
    plain = _MARKER_RE.sub("", re.sub(r"[*_`#>]", "", text))
    return _preview(plain, limit)


def _render_images(text: str, image: ImageRef | None) -> str:
    """Marker → ![alt](url), or removed when there's no picture for it."""

    def swap(prose: str) -> str:
        if image is None:
            return _IMAGE_RE.sub("", prose)
        alt = _one_line(image.alt, MAX_IMAGE_DESCRIPTION)
        for char in ("\\", "[", "]"):
            alt = alt.replace(char, "\\" + char)
        return _IMAGE_RE.sub(lambda _m: f"![{alt}]({_link_target(image.url)})", prose)

    return _tidy_blank_lines(_map_prose(text, swap).split("\n"))


def count_words(draft: BlogDraft) -> int:
    """Words of prose (intro, sections, conclusion), without citation or image markers."""
    text = "\n".join([draft.intro, *(s.body for s in draft.sections), draft.conclusion])
    return len(_WORD_RE.findall(_MARKER_RE.sub("", _IMAGE_RE.sub("", text))))


def assemble_markdown(
    draft: BlogDraft,
    sources: list[Source],
    *,
    citations: bool = True,
    images: Mapping[int, ImageRef] | None = None,
) -> str:
    """The final blog: # title, intro, ## sections, ## Conclusion, ## References (cited only).
    `images`: section index → picture, shown where that section's marker is."""
    images = images or {}
    by_id = {s.id: s for s in sources}
    cited: list[int] = []

    def link(text: str) -> str:
        linked, ids = link_citations(text, by_id, citations=citations)
        cited.extend(i for i in ids if i not in cited)
        return linked

    parts = [f"# {' '.join(draft.title.split())}"]
    if draft.intro.strip():
        parts.append(link(draft.intro))
    for index, section in enumerate(draft.sections):
        body = _render_images(link(section.body), images.get(index))
        parts.append(f"## {' '.join(section.heading.split())}\n\n{body}")
    if draft.conclusion.strip():
        parts.append(f"## Conclusion\n\n{link(draft.conclusion)}")
    if citations and cited:
        references = "\n".join(
            f"- \\[{i}\\] [{_escape_title(by_id[i].title)}]({_link_target(by_id[i].url)})"
            for i in sorted(cited)
        )
        parts.append(f"## References\n\n{references}")
    return "\n\n".join(parts) + "\n"


def assemble(
    draft: BlogDraft,
    sources: list[Source],
    options: BlogOptions,
    images: Mapping[int, ImageRef] | None = None,
) -> Assembled:
    return Assembled(
        content_md=assemble_markdown(
            draft, sources, citations=options.citations, images=images if options.images else None
        ),
        word_count=count_words(draft),
    )


def parse_target(text: str, section_count: int) -> str | None:
    """The planner's "section 2" / "intro" / "conclusion" → "s1" / "intro" / "conclusion"."""
    target = text.strip().lower()
    if target.startswith("intro"):
        return INTRO
    if target.startswith(("conclusion", "summary", "outro")):
        return CONCLUSION
    number = _NUMBER_RE.search(target)
    if number and ("section" in target or target.startswith("s") or target.isdigit()):
        n = int(number.group())  # the planner sees sections numbered from 1
        if 1 <= n <= section_count:
            return f"s{n - 1}"
    return None


def clean_edit_plan(plan: EditPlanDraft, draft: BlogDraft) -> EditPlan:
    """Keep only edits that point at real parts; merge duplicates; check the new title."""
    edits: dict[str, str] = {}
    for edit in plan.edits:
        target = parse_target(edit.target, len(draft.sections))
        instruction = " ".join(edit.instruction.split())
        if target is None or not instruction:
            continue
        merged = f"{edits[target]} Also: {instruction}" if target in edits else instruction
        edits[target] = merged[:MAX_EDIT_CHARS]
    new_title = " ".join((plan.new_title or "").split())[:BLOG_TITLE_MAX_LENGTH] or None
    if new_title == draft.title:
        new_title = None
    if not edits and new_title is None:
        raise WritingError(
            "Couldn't match your instructions to any part of the blog. Try naming the section."
        )
    return EditPlan(edits=edits, new_title=new_title)


def _section_index(target: str) -> int | None:
    return int(target[1:]) if target.startswith("s") and target[1:].isdigit() else None


def _preview(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[:limit].rsplit(" ", 1)[0] + " …"


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------


def _keywords(options: BlogOptions) -> str:
    return ", ".join(options.keywords) or "none"


def _guidance(guidance: str | None) -> str:
    return prompts.GUIDANCE.format(guidance=guidance) if guidance else ""


def _edit_suffix(current: str | None, instruction: str | None) -> str:
    if current is None or not instruction:
        return ""
    return prompts.EDIT_SUFFIX.format(current=current, instruction=instruction)


def section_sources(ctx: WritingContext, index: int) -> list[Source]:
    """The section's own sources (original numbers kept); all of them if it has none."""
    ids = set(ctx.outline.sections[index].source_ids)
    return [s for s in ctx.sources if s.id in ids] or ctx.sources


def section_messages(
    ctx: WritingContext,
    index: int,
    *,
    guidance: str | None = None,
    current: str | None = None,
    instruction: str | None = None,
) -> list[BaseMessage]:
    options = ctx.options
    section = ctx.outline.sections[index]
    targets = word_targets(options, [s.depth for s in ctx.outline.sections])
    headings = "\n".join(
        f"{n}. {s.heading}" + ("   <- this one" if n - 1 == index else "")
        for n, s in enumerate(ctx.outline.sections, start=1)
    )
    system = prompts.SECTION_WRITER_SYSTEM.format(
        audience=options.audience,
        tone=options.tone,
        format_rule=prompts.FORMAT_RULES[options.format],
        words=targets.sections[index],
        citation_rule=prompts.CITATION_RULE_ON if options.citations else prompts.CITATION_RULE_OFF,
        keywords=_keywords(options),
    )
    user = prompts.SECTION_WRITER_USER.format(
        title=ctx.outline.title,
        topic=ctx.topic,
        headings=headings,
        number=index + 1,
        heading=section.heading,
        key_points="\n".join(f"- {p}" for p in section.key_points) or "- (follow the heading)",
        guidance=_guidance(guidance),
        sources=format_sources(section_sources(ctx, index)),
    )
    image_rule = ""
    idea = section.image_prompt if options.images else None
    if current is not None and find_image_marker(current):
        image_rule = prompts.KEEP_IMAGE_RULE
    elif idea:
        image_rule = prompts.IMAGE_PLACEMENT_RULE.format(idea=_one_line(idea, 300))
    return [
        SystemMessage(system),
        HumanMessage(user + image_rule + _edit_suffix(current, instruction)),
    ]


def frame_messages(
    ctx: WritingContext,
    kind: str,
    sections: Sequence[WrittenSection],
    *,
    guidance: str | None = None,
    current: str | None = None,
    instruction: str | None = None,
) -> list[BaseMessage]:
    """Messages for the intro or the conclusion, written FROM the sections' actual text."""
    options = ctx.options
    targets = word_targets(options, [s.depth for s in ctx.outline.sections])
    template = prompts.INTRO_WRITER_SYSTEM if kind == INTRO else prompts.CONCLUSION_WRITER_SYSTEM
    system = template.format(
        audience=options.audience,
        tone=options.tone,
        format_rule=prompts.FORMAT_RULES[options.format],
        words=targets.intro if kind == INTRO else targets.conclusion,
        keywords=_keywords(options),
    )
    body = "\n\n".join(f"## {s.heading}\n{_preview(s.body, FRAME_PREVIEW_CHARS)}" for s in sections)
    user = prompts.FRAME_WRITER_USER.format(
        title=ctx.outline.title, topic=ctx.topic, sections=body, guidance=_guidance(guidance)
    )
    return [SystemMessage(system), HumanMessage(user + _edit_suffix(current, instruction))]


def edit_planner_messages(draft: BlogDraft, instructions: str) -> list[BaseMessage]:
    parts = [
        f"intro: {_preview(draft.intro, PLAN_PREVIEW_CHARS)}",
        *(
            f"section {n}: {s.heading} | {_preview(s.body, PLAN_PREVIEW_CHARS)}"
            for n, s in enumerate(draft.sections, start=1)
        ),
        f"conclusion: {_preview(draft.conclusion, PLAN_PREVIEW_CHARS)}",
    ]
    return [
        SystemMessage(prompts.EDIT_PLANNER_SYSTEM),
        HumanMessage(
            prompts.EDIT_PLANNER_USER.format(
                title=draft.title, parts="\n".join(parts), instructions=instructions
            )
        ),
    ]


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------


async def write_unit(
    deps: WritingDeps,
    ctx: WritingContext,
    target: str,
    *,
    sections: Sequence[WrittenSection] | None = None,
    guidance: str | None = None,
    current: str | None = None,
    instruction: str | None = None,
) -> str:
    """Write (or, with `current` + `instruction`, rewrite) one part: "s<i>", "intro" or
    "conclusion". The intro and conclusion need the written `sections`.

    Returns cleaned Markdown. Raises WritingError if the AI fails or returns nothing.
    """
    index = _section_index(target)
    if index is not None:
        heading: str | None = ctx.outline.sections[index].heading
        what = f"the section '{heading}'"
        messages = section_messages(
            ctx, index, guidance=guidance, current=current, instruction=instruction
        )
    elif target in (INTRO, CONCLUSION):
        if sections is None:
            raise ValueError("the intro and conclusion are written from the sections")
        heading = None
        what = "the introduction" if target == INTRO else "the conclusion"
        messages = frame_messages(
            ctx, target, sections, guidance=guidance, current=current, instruction=instruction
        )
    else:
        raise ValueError(f"unknown target: {target!r}")

    writer = deps.make_writer(TEMPERATURE_BY_CREATIVITY[ctx.options.creativity])
    try:
        reply = await writer.ainvoke(messages)
    except Exception as exc:
        logger.exception("blog writing: LLM call failed (%s)", target)
        raise WritingError(f"The AI couldn't write {what}. Please try again.") from exc

    text = reply.text if isinstance(reply, BaseMessage) else str(reply)
    # Only sections cite; a stray [n] in the intro/conclusion is removed.
    no_citations = index is None or not ctx.options.citations
    body = clean_body(text, heading, strip_citations=no_citations)
    if index is None:  # pictures only go in sections
        body = normalize_image_marker(body, wanted=False)
    else:
        idea = ctx.outline.sections[index].image_prompt if ctx.options.images else None
        keep = find_image_marker(current) if current else None
        body = normalize_image_marker(body, wanted=bool(idea or keep), fallback=keep or idea)
    if not body:
        raise WritingError(f"The AI couldn't write {what}. Please try again.")
    return body


def build_sections_graph(
    deps: WritingDeps,
    ctx: WritingContext,
    *,
    guidance: str | None = None,
    on_section_done: OnSectionDone | None = None,
) -> SectionsGraph:
    """START ──Send xN──→ write_section (parallel) ──→ END. Same fan-out as research's search."""

    def dispatch(state: WritingState) -> list[Send]:
        return [Send(SECTION_NODE, SectionTask(index=i)) for i in range(state["section_count"])]

    async def write_section(task: SectionTask) -> WritingState:
        index = task["index"]
        body = await write_unit(deps, ctx, f"s{index}", guidance=guidance)
        section = WrittenSection(heading=ctx.outline.sections[index].heading, body=body)
        if on_section_done is not None:
            await on_section_done(index, section)
        return {"written": [IndexedSection(index=index, section=section)]}

    graph = StateGraph(WritingState)
    # LangGraph's add_node stubs reject typed-dict Send inputs; mypy reports it under one code
    # or the other depending on its cache, hence both.
    graph.add_node(SECTION_NODE, write_section, input_schema=SectionTask)  # type: ignore[arg-type, call-overload, unused-ignore]
    graph.add_conditional_edges(START, dispatch, [SECTION_NODE])
    graph.add_edge(SECTION_NODE, END)
    return graph.compile()


async def write_sections(
    deps: WritingDeps,
    ctx: WritingContext,
    *,
    guidance: str | None = None,
    on_section_done: OnSectionDone | None = None,
) -> list[WrittenSection]:
    """Every section in parallel; returned in outline order whatever order they finish in."""
    graph = build_sections_graph(deps, ctx, guidance=guidance, on_section_done=on_section_done)
    try:
        state = await graph.ainvoke({"section_count": len(ctx.outline.sections)})
    except WritingError:
        raise
    except Exception as exc:
        logger.exception("blog writing: unexpected failure")
        raise WritingError("Writing failed unexpectedly. Please try again.") from exc
    written: list[IndexedSection] = sorted(state["written"], key=lambda w: w["index"])
    return [w["section"] for w in written]


async def write_frame(
    deps: WritingDeps,
    ctx: WritingContext,
    sections: Sequence[WrittenSection],
    *,
    guidance: str | None = None,
) -> tuple[str, str]:
    """The intro and conclusion, in parallel (asyncio.gather ≈ Promise.all)."""
    intro, conclusion = await asyncio.gather(
        write_unit(deps, ctx, INTRO, sections=sections, guidance=guidance),
        write_unit(deps, ctx, CONCLUSION, sections=sections, guidance=guidance),
    )
    return intro, conclusion


async def _report(on_stage: OnStage | None, stage: str) -> None:
    if on_stage is not None:
        await on_stage(stage)


async def write_draft(
    deps: WritingDeps,
    ctx: WritingContext,
    *,
    guidance: str | None = None,
    on_stage: OnStage | None = None,
    on_section_done: OnSectionDone | None = None,
    after_sections: Callable[[list[WrittenSection]], Awaitable[None]] | None = None,
) -> BlogDraft:
    """Write the whole blog. `guidance` is the author's reason when they rejected a draft.

    `after_sections` runs alongside the intro/conclusion once the sections exist (the runner
    generates the pictures there, so they don't add to the wait).
    """
    guidance = " ".join((guidance or "").split())[:MAX_INSTRUCTION_CHARS] or None
    await _report(on_stage, STAGE_WRITING_SECTIONS)
    sections = await write_sections(deps, ctx, guidance=guidance, on_section_done=on_section_done)
    await _report(on_stage, STAGE_WRITING_FRAME)
    frame = write_frame(deps, ctx, sections, guidance=guidance)
    if after_sections is None:
        intro, conclusion = await frame
    else:
        (intro, conclusion), _ = await asyncio.gather(frame, after_sections(sections))
    return BlogDraft(title=ctx.outline.title, intro=intro, sections=sections, conclusion=conclusion)


# ---------------------------------------------------------------------------
# Revising (the author's "edit" in the review)
# ---------------------------------------------------------------------------


async def apply_edits(
    deps: WritingDeps, ctx: WritingContext, draft: BlogDraft, plan: EditPlan
) -> BlogDraft:
    """Rewrite only the targeted parts. If any section changed, the intro and conclusion are
    refreshed from the new text so they still match. Untouched parts are kept word for word."""

    async def rewrite_section(index: int, instruction: str) -> tuple[int, str]:
        current = draft.sections[index].body
        body = await write_unit(deps, ctx, f"s{index}", current=current, instruction=instruction)
        return index, body

    section_edits = {
        index: instruction
        for target, instruction in plan.edits.items()
        if (index := _section_index(target)) is not None
    }
    rewritten = dict(
        await asyncio.gather(*(rewrite_section(i, text) for i, text in section_edits.items()))
    )
    sections = [
        WrittenSection(heading=s.heading, body=rewritten.get(i, s.body))
        for i, s in enumerate(draft.sections)
    ]

    frame_edits: dict[str, str] = {}
    for kind in (INTRO, CONCLUSION):
        extra = plan.edits.get(kind)
        if section_edits:
            frame_edits[kind] = prompts.FRAME_REFRESH + (f" Also: {extra}" if extra else "")
        elif extra:
            frame_edits[kind] = extra

    async def rewrite_frame(kind: str, instruction: str) -> tuple[str, str]:
        current = draft.intro if kind == INTRO else draft.conclusion
        text = await write_unit(
            deps, ctx, kind, sections=sections, current=current, instruction=instruction
        )
        return kind, text

    frame = dict(await asyncio.gather(*(rewrite_frame(k, text) for k, text in frame_edits.items())))
    return BlogDraft(
        title=plan.new_title or draft.title,
        intro=frame.get(INTRO, draft.intro),
        sections=sections,
        conclusion=frame.get(CONCLUSION, draft.conclusion),
    )


async def revise_draft(
    deps: WritingDeps,
    ctx: WritingContext,
    draft: BlogDraft,
    instructions: str,
    *,
    on_stage: OnStage | None = None,
) -> BlogDraft:
    """The author's edit request (all changes at once) → a new draft.

    A failure raises WritingError; the caller keeps the previous draft.
    """
    request = instructions.strip()[:MAX_INSTRUCTION_CHARS]
    if not request:
        raise WritingError("Please describe what to change.")
    await _report(on_stage, STAGE_PLANNING_EDITS)
    plan_draft = await ask_structured(
        deps.llm,
        EditPlanDraft,
        edit_planner_messages(draft, request),
        "understand your change request",
        error=WritingError,
    )
    plan = clean_edit_plan(plan_draft, draft)
    logger.info(
        "blog writing: edit plan targets=%s new_title=%s",
        sorted(plan.edits),
        plan.new_title is not None,
    )
    await _report(on_stage, STAGE_REVISING)
    return await apply_edits(deps, ctx, draft, plan)
