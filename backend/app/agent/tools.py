"""Tools the agent may call. The docstring is what the LLM reads to decide when to use one.

`@tool` turns a normal function into a LangChain tool: name, description and argument
schema come from the function name, docstring and type hints.
"""

import ast
import logging
import operator
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from langchain_core.tools import BaseTool, tool

from app.core.config import Settings

logger = logging.getLogger(__name__)

# Only these operators are allowed. We never call eval(): it would run arbitrary code.
_BIN_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
MAX_EXPRESSION_CHARS = 200
MAX_EXPONENT = 100  # stops "9**9**9"-style requests from eating the CPU


def _evaluate(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _evaluate(node.body)
    # bool is a subclass of int in Python, so exclude it explicitly (True + 1 is not maths).
    value = node.value if isinstance(node, ast.Constant) else None
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left, right = _evaluate(node.left), _evaluate(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > MAX_EXPONENT:
            raise ValueError("exponent too large")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_evaluate(node.operand))
    raise ValueError("unsupported expression")


def evaluate_expression(expression: str) -> str:
    """Safely evaluate basic arithmetic. Returns the result or an 'Error: ...' string."""
    if len(expression) > MAX_EXPRESSION_CHARS:
        return "Error: expression too long"
    try:
        result = _evaluate(ast.parse(expression, mode="eval"))
    except ZeroDivisionError:
        return "Error: division by zero"
    except (ValueError, SyntaxError, OverflowError) as exc:
        return f"Error: {exc}"
    return str(int(result)) if result.is_integer() else str(result)


@tool
def calculator(expression: str) -> str:
    """Evaluate an arithmetic expression, e.g. "12 * (3 + 4) / 2".

    Supports + - * / // % ** and parentheses. Use it for any exact maths.
    """
    return evaluate_expression(expression)


@tool
def get_current_time(timezone: str = "UTC") -> str:
    """Get the current date and time in an IANA timezone such as "UTC" or "Asia/Kolkata"."""
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return f"Error: unknown timezone {timezone!r}"
    return datetime.now(UTC).astimezone(zone).isoformat(timespec="seconds")


TOOLS: list[BaseTool] = [calculator, get_current_time]


# ---------------------------------------------------------------------------
# Web search (Tavily)
# ---------------------------------------------------------------------------

MAX_QUERY_CHARS = 400
MAX_SNIPPET_CHARS = 500  # per result: keeps the LLM prompt (and the bill) small
SEARCH_TIMEOUT_SECONDS = 20.0
SearchTopic = Literal["general", "news"]


class SearchClient(Protocol):
    """What we need from a search provider (≈ a TS interface).

    `tavily.AsyncTavilyClient` already matches it; tests pass a fake.
    """

    # `timeout` is Tavily's own parameter name, so we keep it (ASYNC109 is about our own APIs).
    async def search(
        self,
        query: str,
        *,
        topic: SearchTopic,
        max_results: int,
        timeout: float,  # noqa: ASYNC109
    ) -> dict[str, Any]: ...


def format_search_results(response: dict[str, Any]) -> str:
    """Turn Tavily's JSON into a short numbered list the LLM can read and cite."""
    results = response.get("results") or []
    if not results:
        return "No results found."
    lines: list[str] = []
    for number, result in enumerate(results, start=1):
        title = str(result.get("title") or "Untitled").strip()
        url = str(result.get("url") or "").strip()
        snippet = " ".join(str(result.get("content") or "").split())
        if len(snippet) > MAX_SNIPPET_CHARS:
            snippet = snippet[:MAX_SNIPPET_CHARS].rstrip() + "…"
        lines.append(f"[{number}] {title}\nURL: {url}\n{snippet}")
    return "\n\n".join(lines)


def make_web_search_tool(client: SearchClient, max_results: int) -> BaseTool:
    """Build the `web_search` tool around a client (a closure, so tests can inject a fake)."""

    @tool
    async def web_search(query: str, topic: SearchTopic = "general") -> str:
        """Search the web for up-to-date information.

        Use it for recent events, news, prices, or any fact you are not sure about.
        Use topic="news" for current events. Cite the URLs of the sources you use.
        """
        query = query.strip()
        if not query:
            return "Error: empty search query"
        if len(query) > MAX_QUERY_CHARS:
            return "Error: search query too long"
        try:
            response = await client.search(
                query, topic=topic, max_results=max_results, timeout=SEARCH_TIMEOUT_SECONDS
            )
        except Exception:
            # Never crash the chat: the LLM gets a short error and can tell the user.
            logger.exception("web_search failed")
            return "Error: web search is unavailable right now"
        logger.info("web_search topic=%s results=%d", topic, len(response.get("results") or []))
        logger.debug("web_search query: %r", query)
        return format_search_results(response)

    return web_search


def build_tools(settings: Settings) -> list[BaseTool]:
    """All tools for the real app. Web search is added only when a Tavily key is set."""
    tools = list(TOOLS)
    api_key = settings.tavily_api_key.get_secret_value()
    if api_key:
        # Imported here so tests (and setups without a key) never load the HTTP client.
        from tavily import AsyncTavilyClient

        client = AsyncTavilyClient(api_key=api_key)
        tools.append(make_web_search_tool(client, settings.tavily_max_results))
    else:
        logger.warning("TAVILY_API_KEY is not set: the web_search tool is disabled.")
    return tools
