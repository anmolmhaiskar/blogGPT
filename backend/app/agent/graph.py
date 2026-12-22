"""The agent: a small LangGraph state machine.

    START → agent ──(LLM asked for a tool?)──yes──→ tools ──→ agent → ...
                  └─────────────no────────────→ END

The graph is *stateless*: every request passes in the full history loaded from our
database, so there is no LangGraph checkpointer and nothing to keep in sync.
"""

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import SystemMessage
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from app.agent.prompts import SYSTEM_PROMPT
from app.agent.tools import TOOLS
from app.core.config import Settings

AGENT_NODE = "agent"
TOOLS_NODE = "tools"

Agent = CompiledStateGraph[Any, Any, Any, Any]


def build_agent(model: BaseChatModel, tools: list[BaseTool] | None = None) -> Agent:
    """Wire the LLM and tools into a graph. Any LangChain chat model works (tests pass a fake)."""
    tools = TOOLS if tools is None else tools
    llm = model.bind_tools(tools)

    async def call_model(state: MessagesState) -> dict[str, Any]:
        response = await llm.ainvoke([SystemMessage(SYSTEM_PROMPT), *state["messages"]])
        return {"messages": [response]}

    graph = StateGraph(MessagesState)
    graph.add_node(AGENT_NODE, call_model)
    graph.add_node(TOOLS_NODE, ToolNode(tools))
    graph.add_edge(START, AGENT_NODE)
    # tools_condition: go to "tools" if the last AI message has tool_calls, else END.
    graph.add_conditional_edges(AGENT_NODE, tools_condition, {"tools": TOOLS_NODE, END: END})
    graph.add_edge(TOOLS_NODE, AGENT_NODE)
    return graph.compile()


def create_chat_model(
    settings: Settings,
    *,
    model: str | None = None,
    temperature: float | None = None,
    streaming: bool = True,
) -> BaseChatModel:
    """The real LLM. Imported here (not at the top) so tests never load the OpenAI client.

    Defaults are the chat agent's; the blog writer passes its own model/temperature.
    """
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=model or settings.openai_model,
        api_key=settings.openai_api_key,
        timeout=settings.openai_timeout_seconds,
        max_retries=2,
        streaming=streaming,
        temperature=temperature,
    )


def recursion_limit(max_steps: int) -> int:
    """LangGraph counts every node run as a step; one agent→tools round is two of them."""
    return max_steps * 2
