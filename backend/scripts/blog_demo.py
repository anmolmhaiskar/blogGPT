"""Write a whole blog for real, with the review loop in the terminal. Nothing goes in the DB.

    research → outline (auto-approved) → sections in parallel → intro + conclusion
    → saved as backend/media/demo/<slug>.md → you review:
        a                    approve (done)
        e <instructions>     edit: all your changes at once, e.g.
                             "e make section 2 shorter and add an example; punchier title"
        r <reason>           reject: rewrite the whole blog with your reason

Needs OPENAI_API_KEY and TAVILY_API_KEY in the repo-root .env.
Cost: roughly 3-6 cents per draft, 1-2 cents per edit, plus 3-5 Tavily credits.
--images: up to 4 pictures (a few cents each; check OpenAI's image pricing), saved next to
the .md in media/demo/<slug>/ so the Markdown preview shows them.

Run from the backend/ folder:
    uv run python -m scripts.blog_demo "How vector databases work" \
        --audience beginners --tone casual --length medium --format explainer \
        --creativity balanced --keywords "embeddings,similarity search"
"""

import argparse
import asyncio
import logging
import re
import sys
import time
from pathlib import Path

from app.blog.deps import (
    BlogNotConfiguredError,
    ImageDeps,
    create_image_deps,
    create_research_deps,
    create_writing_deps,
)
from app.blog.domain import BlogDraft, BlogOptions, Source, WrittenSection
from app.blog.images import image_prompt, images_to_make
from app.blog.research import ResearchError, run_research
from app.blog.writing import (
    MAX_EDIT_ROUNDS,
    ImageRef,
    WritingContext,
    WritingError,
    assemble,
    revise_draft,
    write_draft,
)
from app.core.config import get_settings

AUDIENCES = "beginners, practitioners, experts, business leaders (or anything)"
TONES = "conversational, professional, academic, witty, persuasive (or anything)"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Topic -> reviewed blog (no DB, no API).")
    parser.add_argument("topic")
    parser.add_argument("--audience", default="general readers", help=AUDIENCES)
    parser.add_argument("--tone", default="conversational", help=TONES)
    parser.add_argument("--length", choices=["short", "medium", "long"], default="medium")
    parser.add_argument(
        "--format",
        choices=["explainer", "how_to", "listicle", "comparison", "opinion"],
        default="explainer",
    )
    parser.add_argument(
        "--creativity", choices=["precise", "balanced", "creative"], default="balanced"
    )
    parser.add_argument("--keywords", default="", help="comma-separated")
    parser.add_argument("--images", action="store_true", help="AI pictures (up to 4)")
    parser.add_argument("--no-citations", action="store_true", help="no [n] links/References")
    parser.add_argument("--yes", action="store_true", help="approve the first draft, no prompts")
    return parser.parse_args()


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "blog"


def save(
    path: Path,
    draft: BlogDraft,
    sources: list[Source],
    options: BlogOptions,
    images: dict[int, ImageRef],
) -> tuple[int, int]:
    """Write the .md; returns (words, citation links)."""
    result = assemble(draft, sources, options, images)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.content_md, encoding="utf-8")
    return result.word_count, len(re.findall(r"\[\[\d+\]\]\(", result.content_md))


async def make_pictures(
    deps: ImageDeps, path: Path, draft: BlogDraft, images: dict[int, ImageRef]
) -> None:
    """The demo's own small version of app/blog/images.py: files next to the .md, relative
    links (so VS Code's preview shows them). Existing pictures are kept (no paying twice)."""
    folder = path.with_suffix("")
    for index, description in images_to_make(draft.sections, images.keys()):
        prompt = image_prompt(draft.title, draft.sections[index], description)
        try:
            data = await deps.client.generate(prompt)
        except Exception as exc:  # a picture is never worth stopping the demo for
            print(f"  ✗ picture for section {index + 1} failed: {exc}")
            continue
        folder.mkdir(parents=True, exist_ok=True)
        file = folder / f"section-{index + 1}.{deps.client.format}"
        file.write_bytes(data)
        images[index] = ImageRef(url=f"{folder.name}/{file.name}", alt=description)
        print(f"  🖼  section {index + 1}: {description}")


def ask(prompt: str) -> tuple[str, str]:
    """Read one review answer: ("a" | "e" | "r" | "q", text)."""
    while True:
        try:
            raw = input(prompt).strip()
        except EOFError:
            return "q", ""
        action, _, text = raw.partition(" ")
        action = action.lower().rstrip(":")[:1]
        text = text.strip().lstrip(":").strip()
        if action == "a" or action == "q":
            return action, ""
        if action in ("e", "r") and text:
            return action, text
        print("  Type: a  |  e <what to change>  |  r <why>  |  q (quit)")


async def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.WARNING)  # keep the output readable
    options = BlogOptions(
        audience=args.audience,
        tone=args.tone,
        length=args.length,
        format=args.format,
        creativity=args.creativity,
        keywords=[k for k in args.keywords.split(",") if k.strip()],
        images=args.images,
        citations=not args.no_citations,
    )
    settings = get_settings()
    try:
        research_deps = create_research_deps(settings)
        writing_deps = create_writing_deps(settings)
        image_deps = create_image_deps(settings) if args.images else None
    except BlogNotConfiguredError as exc:
        print(f"Not configured: {exc}", file=sys.stderr)
        return 1

    started = time.monotonic()

    def stamp() -> str:
        return f"[{time.monotonic() - started:5.1f}s]"

    async def on_stage(stage: str) -> None:
        print(f"{stamp()} {stage.replace('_', ' ')}…")

    async def on_section_done(index: int, section: WrittenSection) -> None:
        print(f"{stamp()}   ✓ section {index + 1}: {section.heading}")

    try:
        research = await run_research(research_deps, args.topic, options, on_stage=on_stage)
    except ResearchError as exc:
        print(f"Research failed: {exc}", file=sys.stderr)
        return 1

    outline = research.outline
    print(f"\nOUTLINE (auto-approved): {outline.title}")
    for number, section in enumerate(outline.sections, start=1):
        picture = "  🖼 " if section.image_prompt else ""
        print(
            f"  {number}. {section.heading}  [{section.depth}]  "
            f"sources {section.source_ids}{picture}"
        )
    print()

    ctx = WritingContext(
        topic=args.topic, options=options, outline=outline, sources=research.sources
    )
    path = settings.media_dir / "demo" / f"{slugify(outline.title)}.md"
    try:
        draft = await write_draft(
            writing_deps, ctx, on_stage=on_stage, on_section_done=on_section_done
        )
    except WritingError as exc:
        print(f"Writing failed: {exc}", file=sys.stderr)
        return 1

    rounds = 0
    images: dict[int, ImageRef] = {}
    while True:
        if image_deps is not None:
            print(f"{stamp()} generating pictures…")
            await make_pictures(image_deps, path, draft, images)
        words, links = save(path, draft, research.sources, options, images)
        print(f"\n{stamp()} Draft saved: {path}  ({words} words). Preview it: Cmd+Shift+V")
        if options.citations:
            print(
                f"  citations: {links} links"
                + ("  ⚠ none: try 'r cite your sources'" if not links else "")
            )
        if args.yes:
            break
        if rounds >= MAX_EDIT_ROUNDS:
            print(f"Reached the limit of {MAX_EDIT_ROUNDS} edit rounds; keeping this draft.")
            break
        action, text = ask("\n[a]pprove / [e]dit <instructions> / [r]eject <reason> / [q]uit > ")
        if action in ("a", "q"):
            break
        rounds += 1
        try:
            if action == "e":
                draft = await revise_draft(writing_deps, ctx, draft, text, on_stage=on_stage)
            else:
                draft = await write_draft(
                    writing_deps,
                    ctx,
                    guidance=text,
                    on_stage=on_stage,
                    on_section_done=on_section_done,
                )
        except WritingError as exc:
            print(f"  {exc}  (the previous draft is kept)")

    print(f"\nDone: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
