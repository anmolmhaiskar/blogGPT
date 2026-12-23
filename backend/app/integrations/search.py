"""Web search (Tavily), shared by the chat `web_search` tool and the blog research graph.

`SearchClient` is the interface (a Protocol). `tavily.AsyncTavilyClient`
already matches it; tests pass a fake. To switch providers, write a class with the same
`search()` method and return it from `create_search_client()`.
"""

from typing import Any, Literal, Protocol

from app.core.config import Settings

MAX_SNIPPET_CHARS = 500
SEARCH_TIMEOUT_SECONDS = 20.0
SearchTopic = Literal["general", "news"]


class SearchClient(Protocol):
    async def search(
        self,
        query: str,
        *,
        topic: SearchTopic,
        max_results: int,
        timeout: float,  # noqa: ASYNC109
    ) -> dict[str, Any]: ...


def clean_snippet(text: object, limit: int = MAX_SNIPPET_CHARS) -> str:
    """Collapse whitespace and cut long page text to `limit` characters."""
    snippet = " ".join(str(text or "").split())
    if len(snippet) > limit:
        snippet = snippet[:limit].rstrip() + "…"
    return snippet


def create_search_client(settings: Settings) -> SearchClient | None:
    """The real Tavily client, or None when TAVILY_API_KEY isn't set."""
    api_key = settings.tavily_api_key.get_secret_value()
    if not api_key:
        return None
    from tavily import AsyncTavilyClient

    client: SearchClient = AsyncTavilyClient(api_key=api_key)
    return client
