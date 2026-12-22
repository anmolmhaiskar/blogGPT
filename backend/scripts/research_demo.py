"""Run the blog research graph for real and print the result. Nothing is saved.

Needs OPENAI_API_KEY and TAVILY_API_KEY in the repo-root .env.
Cost per run: roughly 1-2 cents of OpenAI usage + 3-5 Tavily credits.

Run from the backend/ folder:
    uv run python -m scripts.research_demo "How vector databases work" \
        --audience beginners --tone casual --length medium --format explainer \
        --keywords "embeddings,similarity search"
"""

import argparse
import asyncio
import logging
import sys
import time

from app.blog.deps import BlogNotConfiguredError, create_research_deps
from app.blog.domain import BlogOptions
from app.blog.research import ResearchError, run_research
from app.core.config import get_settings


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Topic -> sources + outline (no DB, no API).")
    parser.add_argument("topic")
    parser.add_argument("--audience", default="general readers")
    parser.add_argument("--tone", default="friendly")
    parser.add_argument("--length", choices=["short", "medium", "long"], default="medium")
    parser.add_argument(
        "--format",
        choices=["explainer", "how_to", "listicle", "comparison", "opinion"],
        default="explainer",
    )
    parser.add_argument("--keywords", default="", help="comma-separated")
    parser.add_argument("--images", action="store_true", help="suggest image prompts (later step)")
    parser.add_argument("--diagrams", action="store_true", help="suggest diagrams (later step)")
    return parser.parse_args()


async def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.WARNING)  # keep the output readable
    options = BlogOptions(
        audience=args.audience,
        tone=args.tone,
        length=args.length,
        format=args.format,
        keywords=[k for k in args.keywords.split(",") if k.strip()],
        images=args.images,
        diagrams=args.diagrams,
    )
    try:
        deps = create_research_deps(get_settings())
    except BlogNotConfiguredError as exc:
        print(f"Not configured: {exc}", file=sys.stderr)
        return 1

    started = time.monotonic()

    async def on_stage(stage: str) -> None:
        print(f"[{time.monotonic() - started:5.1f}s] {stage}…")

    try:
        research = await run_research(deps, args.topic, options, on_stage=on_stage)
    except ResearchError as exc:
        print(f"Research failed: {exc}", file=sys.stderr)
        return 1

    print(f"\nDone in {time.monotonic() - started:.1f}s\n")
    print("SEARCH QUERIES")
    for query in research.queries:
        print(f"  - {query.text}  ({query.topic})")
    if research.failed_queries:
        print(f"  failed: {research.failed_queries}")

    print(f"\nSOURCES ({len(research.sources)})")
    for source in research.sources:
        print(f"  [{source.id}] {source.title}\n      {source.url}")

    outline = research.outline
    print(f"\nOUTLINE: {outline.title}")
    for number, section in enumerate(outline.sections, start=1):
        print(
            f"\n  {number}. {section.heading}   [{section.depth}]   sources: {section.source_ids}"
        )
        for point in section.key_points:
            print(f"       • {point}")
        if section.image_prompt:
            print(f"       🖼  image: {section.image_prompt}")
        if section.diagram_idea:
            print(f"       📊 diagram: {section.diagram_idea}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
