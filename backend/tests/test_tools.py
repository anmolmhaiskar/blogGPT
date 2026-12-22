import pytest
from pydantic import SecretStr

from app.agent.tools import (
    build_tools,
    calculator,
    evaluate_expression,
    get_current_time,
    make_web_search_tool,
)
from app.core.config import Settings
from app.integrations.search import MAX_SNIPPET_CHARS
from tests.fakes import FakeSearchClient

TAVILY_RESPONSE = {
    "results": [
        {"title": "First", "url": "https://a.example", "content": "Alpha   news\ntoday"},
        {"title": "Second", "url": "https://b.example", "content": "x" * 2000},
    ]
}


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("12*7", "84"),
        ("12 * (3 + 4) / 2", "42"),
        ("7 / 2", "3.5"),
        ("-3 ** 2", "-9"),
        ("10 % 3", "1"),
    ],
)
def test_calculator_maths(expression: str, expected: str) -> None:
    assert evaluate_expression(expression) == expected


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').system('ls')",  # code execution: must be refused
        "abc",
        "True + 1",
        "2 ** 1000",
        "1 / 0",
        "1 +",
    ],
)
def test_calculator_refuses_bad_input(expression: str) -> None:
    assert evaluate_expression(expression).startswith("Error:")


def test_tools_are_callable_by_the_agent() -> None:
    assert calculator.invoke({"expression": "2+2"}) == "4"
    assert get_current_time.invoke({"timezone": "Asia/Kolkata"}).endswith("+05:30")
    assert get_current_time.invoke({"timezone": "Mars/Base"}).startswith("Error:")


async def test_web_search_formats_results_compactly() -> None:
    client = FakeSearchClient(TAVILY_RESPONSE)
    web_search = make_web_search_tool(client, max_results=3)

    result = await web_search.ainvoke({"query": "  latest news  ", "topic": "news"})

    assert result.startswith("[1] First\nURL: https://a.example\nAlpha news today")
    assert "[2] Second\nURL: https://b.example" in result
    assert "x" * (MAX_SNIPPET_CHARS + 1) not in result  # long pages are cut
    assert client.queries[0]["query"] == "latest news"
    assert client.queries[0]["topic"] == "news"
    assert client.queries[0]["max_results"] == 3


async def test_web_search_no_results() -> None:
    web_search = make_web_search_tool(FakeSearchClient({"results": []}), max_results=5)
    assert await web_search.ainvoke({"query": "zzzz"}) == "No results found."


@pytest.mark.parametrize("query", ["   ", "q" * 401])
async def test_web_search_rejects_bad_queries(query: str) -> None:
    client = FakeSearchClient(TAVILY_RESPONSE)
    web_search = make_web_search_tool(client, max_results=5)
    assert (await web_search.ainvoke({"query": query})).startswith("Error:")
    assert client.queries == []  # never hit the API


async def test_web_search_failure_becomes_error_text() -> None:
    web_search = make_web_search_tool(FakeSearchClient(fail=True), max_results=5)
    result = await web_search.ainvoke({"query": "anything"})
    assert result == "Error: web search is unavailable right now"
    assert "timed out" not in result  # internals never leak


def test_web_search_only_enabled_with_a_key() -> None:
    without_key = [t.name for t in build_tools(Settings(tavily_api_key=SecretStr("")))]
    assert "web_search" not in without_key
    assert {"calculator", "get_current_time"} <= set(without_key)
