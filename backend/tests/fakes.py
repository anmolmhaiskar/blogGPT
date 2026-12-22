"""A scripted chat model: plays back pre-written replies. No network, no API key, no cost."""

import asyncio
import json
from collections.abc import Iterator, Sequence
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.messages.tool import tool_call_chunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field


def ask_tool(name: str, args: dict[str, Any], call_id: str = "call_1") -> AIMessage:
    """A reply in which the 'LLM' asks to run a tool."""
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


class ScriptedChatModel(BaseChatModel):
    replies: list[AIMessage]
    calls: int = 0
    seen: list[list[BaseMessage]] = Field(default_factory=list)  # what each call was sent

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Sequence[Any], **_kwargs: Any) -> "ScriptedChatModel":
        assert all(isinstance(t, BaseTool) for t in tools)
        return self

    def _next(self, messages: list[BaseMessage]) -> AIMessage:
        self.seen.append(messages)
        reply = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return reply

    def _generate(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **_: Any
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._next(messages))])

    def _stream(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **_: Any
    ) -> Iterator[ChatGenerationChunk]:
        reply = self._next(messages)
        if reply.tool_calls:
            chunks = [
                tool_call_chunk(name=c["name"], args=json.dumps(c["args"]), id=c["id"], index=i)
                for i, c in enumerate(reply.tool_calls)
            ]
            yield ChatGenerationChunk(message=AIMessageChunk(content="", tool_call_chunks=chunks))
            return
        words = str(reply.content).split(" ")
        for i, word in enumerate(words):
            yield ChatGenerationChunk(
                message=AIMessageChunk(content=word if i == len(words) - 1 else f"{word} ")
            )


class FakeSearchClient:
    """Stands in for tavily.AsyncTavilyClient: canned responses, records every query.

    responses: per-query answers (falls back to `response`); fail / fail_queries: raise.
    """

    def __init__(
        self,
        response: dict[str, Any] | None = None,
        *,
        fail: bool = False,
        responses: dict[str, dict[str, Any]] | None = None,
        fail_queries: set[str] | None = None,
    ) -> None:
        self.response = response or {"results": []}
        self.fail = fail
        self.responses = responses or {}
        self.fail_queries = fail_queries or set()
        self.queries: list[dict[str, Any]] = []

    async def search(self, query: str, **kwargs: Any) -> dict[str, Any]:
        self.queries.append({"query": query, **kwargs})
        if self.fail or query in self.fail_queries:
            raise TimeoutError("tavily timed out")
        return self.responses.get(query, self.response)


class FakeStructuredLLM:
    """Stands in for a chat model's `.with_structured_output(Schema)`.

    `replies` maps a schema class to the objects to return, in order (the last one repeats).
    An Exception in the list is raised instead. `prompts[Schema]` records what was sent.
    """

    def __init__(self, replies: dict[type[BaseModel], list[BaseModel | Exception]]) -> None:
        self.replies = {schema: list(items) for schema, items in replies.items()}
        self.prompts: dict[type[BaseModel], list[list[BaseMessage]]] = {}
        self.kwargs: list[dict[str, Any]] = []

    def with_structured_output(self, schema: Any, **kwargs: Any) -> Runnable[Any, Any]:
        self.kwargs.append(kwargs)

        async def call(messages: list[BaseMessage]) -> BaseModel:
            self.prompts.setdefault(schema, []).append(messages)
            queue = self.replies[schema]
            item = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(item, Exception):
                raise item
            return item

        return RunnableLambda(call)


class PromptAwareChatModel(BaseChatModel):
    """Answers based on what the prompt says, so parallel calls get the right reply whatever
    order they run in. `rules`: (substring, reply) pairs, first match wins; a reply that is an
    Exception is raised. `slow`: substring -> seconds to wait first (to shuffle finish order).
    Records every prompt in `prompts`.
    """

    rules: list[tuple[str, Any]] = Field(default_factory=list)
    default: str = "A plain paragraph about the topic."
    slow: dict[str, float] = Field(default_factory=dict)
    prompts: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "prompt-aware"

    def _reply(self, messages: list[BaseMessage]) -> AIMessage:
        self.prompts.append(messages)
        text = "\n".join(str(m.content) for m in messages)
        for needle, reply in self.rules:
            if needle in text:
                if isinstance(reply, Exception):
                    raise reply
                return AIMessage(content=reply)
        return AIMessage(content=self.default)

    def _generate(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **_: Any
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._reply(messages))])

    async def _agenerate(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **_: Any
    ) -> ChatResult:
        text = "\n".join(str(m.content) for m in messages)
        for needle, seconds in self.slow.items():
            if needle in text:
                await asyncio.sleep(seconds)
        return ChatResult(generations=[ChatGeneration(message=self._reply(messages))])

    def texts(self, needle: str) -> list[str]:
        """The full text of every prompt that contains `needle`."""
        joined = ["\n".join(str(m.content) for m in prompt) for prompt in self.prompts]
        return [text for text in joined if needle in text]


class FakeWriterFactory:
    """Stands in for WritingDeps.make_writer: one shared fake model, records temperatures."""

    def __init__(self, model: PromptAwareChatModel | None = None) -> None:
        self.model = model or PromptAwareChatModel()
        self.temperatures: list[float] = []

    def __call__(self, temperature: float) -> PromptAwareChatModel:
        self.temperatures.append(temperature)
        return self.model


class FailingChatModel(ScriptedChatModel):
    replies: list[AIMessage] = Field(default_factory=list)

    def _generate(self, *args: Any, **kwargs: Any) -> ChatResult:
        raise RuntimeError("model exploded")

    def _stream(self, *args: Any, **kwargs: Any) -> Iterator[ChatGenerationChunk]:
        raise RuntimeError("model exploded")


# A valid 1x1 PNG: enough to stand in for a generated picture.
TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    # pragma: allowlist nextline secret
    "1f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082"
)


class FakeImageClient:
    """Stands in for the image model: returns TINY_PNG, records prompts.
    `fail_when`: raise for prompts containing this text. `delay`: seconds to wait first."""

    format = "png"

    def __init__(self, *, fail_when: str | None = None, delay: float = 0.0) -> None:
        self.fail_when = fail_when
        self.delay = delay
        self.prompts: list[str] = []

    async def generate(self, prompt: str) -> bytes:
        self.prompts.append(prompt)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail_when and self.fail_when in prompt:
            raise RuntimeError("image model exploded")
        return TINY_PNG
