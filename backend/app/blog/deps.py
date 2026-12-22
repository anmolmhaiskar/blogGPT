"""What the blog graphs need from the outside world, handed in (not imported).

Same idea as the chat agent: the graph *receives* its LLM and search client, so tests pass
fakes (no network, no keys, no cost) and the real app passes ChatOpenAI + Tavily.
JS parallel: passing a mock `fetch` into a function instead of using the global one.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from langchain_core.runnables import Runnable

from app.core.config import Settings
from app.integrations.images import ImageClient, create_image_client
from app.integrations.search import SearchClient, create_search_client

# Planning, outlining and edit planning should be steady, not creative. The user's
# "creativity" setting only changes the writer.
RESEARCH_TEMPERATURE = 0.2
TEMPERATURE_BY_CREATIVITY = {"precise": 0.2, "balanced": 0.7, "creative": 1.0}


class StructuredLLM(Protocol):
    """Anything with `.with_structured_output()`: a LangChain chat model, or a test fake."""

    def with_structured_output(self, schema: Any, **kwargs: Any) -> Runnable[Any, Any]: ...


@dataclass(frozen=True, slots=True)
class ResearchDeps:
    llm: StructuredLLM
    search: SearchClient
    results_per_query: int = 5
    max_sources: int = 12


@dataclass(frozen=True, slots=True)
class WritingDeps:
    """`llm`: the steady model for structured calls (edit planning).
    `make_writer(temperature)`: a plain-text chat model at the creativity's temperature."""

    llm: StructuredLLM
    make_writer: Callable[[float], Runnable[Any, Any]]


@dataclass(frozen=True, slots=True)
class ImageDeps:
    """`client` makes one picture per call; at most `max_concurrent` run at once (cost and
    rate limits)."""

    client: ImageClient
    max_concurrent: int = 2


class BlogNotConfiguredError(RuntimeError):
    """A key the blog writer needs is missing."""


def create_research_deps(settings: Settings) -> ResearchDeps:
    """The real dependencies. Needs OPENAI_API_KEY and TAVILY_API_KEY."""
    # Imported here so importing this module never loads the OpenAI client.
    from app.agent.graph import create_chat_model

    missing = [
        name
        for name, value in [
            ("OPENAI_API_KEY", settings.openai_api_key.get_secret_value()),
            ("TAVILY_API_KEY", settings.tavily_api_key.get_secret_value()),
        ]
        if not value
    ]
    search = create_search_client(settings)
    if missing or search is None:
        raise BlogNotConfiguredError(f"The blog writer needs: {', '.join(missing)}")
    llm = create_chat_model(
        settings, model=settings.blog_model, temperature=RESEARCH_TEMPERATURE, streaming=False
    )
    return ResearchDeps(
        llm=llm,
        search=search,
        results_per_query=settings.blog_results_per_query,
        max_sources=settings.blog_max_sources,
    )


def create_writing_deps(settings: Settings) -> WritingDeps:
    """The real writer dependencies. Needs OPENAI_API_KEY (no web search while writing)."""
    from app.agent.graph import create_chat_model

    if not settings.openai_api_key.get_secret_value():
        raise BlogNotConfiguredError("The blog writer needs: OPENAI_API_KEY")

    def make_writer(temperature: float) -> Runnable[Any, Any]:
        return create_chat_model(
            settings, model=settings.blog_model, temperature=temperature, streaming=False
        )

    planner = create_chat_model(
        settings, model=settings.blog_model, temperature=RESEARCH_TEMPERATURE, streaming=False
    )
    return WritingDeps(llm=planner, make_writer=make_writer)


def create_image_deps(settings: Settings) -> ImageDeps:
    """The real image generator. Needs OPENAI_API_KEY."""
    client = create_image_client(settings)
    if client is None:
        raise BlogNotConfiguredError("Blog images need: OPENAI_API_KEY")
    return ImageDeps(client=client)
