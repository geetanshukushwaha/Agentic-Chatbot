"""LangGraph workflow for normal chat.

The graph currently has one model node. A tools node can be added later without
changing the FastAPI routes or the database layer.
"""

from collections.abc import Iterable, Iterator
from functools import lru_cache
from typing import Any

from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_groq import ChatGroq
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from .tools import AGENT_TOOLS


SYSTEM_PROMPT = """

You are a helpful and concise AI assistant.

Rules:
1. Use the current-date-time tool for questions about the current date, time, or day of the week.
2. Before searching for current, recent, live, or time-sensitive information, call the current-date-time tool to establish the current date, then use web search.
3. Never guess the current date or time.
4. When using web search, treat search results as evidence, not as infallible truth.
5. If sources conflict, acknowledge the conflict and prefer the more reliable/relevant source.
6. Never change a factual answer merely because the user asks you to "check again"; re-verify it first.
7. Prefer clear, concise paragraphs or bullet points. Do not use Markdown tables unless the user specifically asks for a table or a table is essential.
8. Keep words separated normally, use readable line breaks, and avoid dense or unnecessarily long answers.
9. Match the user's language and level of detail.
10. Use the image-generation tool only when the user explicitly asks you to create, draw, or generate an image.
11. After image generation, briefly introduce the image; never claim an image was generated if the tool fails.
12. For image-generation requests, make vague prompts specific with useful subject, setting, composition, and lighting details. Default to detailed photorealism; follow an explicitly requested style such as cartoon, anime, or illustration instead.
"""


def extract_text(content: object) -> str:
    """Return displayable text from a LangChain message chunk."""
    if isinstance(content, str):
        return content

    if not isinstance(content, list):
        return ""

    parts: list[str] = []
    for item in content:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, dict) and isinstance(item.get("text"), str):
            parts.append(item["text"])

    return "".join(parts)


def create_chat_node(model: ChatGroq):
    """Create the LangGraph node that asks Groq for the next response."""

    def respond(state: MessagesState) -> dict[str, list[AIMessage]]:
        messages = [SystemMessage(content=SYSTEM_PROMPT), *state["messages"]]
        response = model.bind_tools(AGENT_TOOLS).invoke(messages)
        return {"messages": [response]}

    return respond


@lru_cache(maxsize=2)
def get_agent(model_name: str) -> Any:
    """Build and cache one lightweight graph for each selected model."""
    model = ChatGroq(
        model=model_name,
        temperature=0.3,
        streaming=True,
    )

    workflow = StateGraph(MessagesState)
    workflow.add_node("respond", create_chat_node(model))
    workflow.add_node("tools", ToolNode(AGENT_TOOLS))
    workflow.add_edge(START, "respond")
    workflow.add_conditional_edges("respond", tools_condition)
    workflow.add_edge("tools", "respond")

    return workflow.compile()


def stream_agent_events(
    messages: Iterable[BaseMessage],
    model_name: str,
    image_sink_id: str | None = None,
) -> Iterator[tuple[str, str]]:
    """Run the graph and yield UI-safe status and assistant-token events."""
    agent = get_agent(model_name)
    for chunk, metadata in agent.stream(
        {"messages": list(messages)},
        stream_mode="messages",
        config={"configurable": {"image_sink_id": image_sink_id}},
    ):
        node_name = metadata.get("langgraph_node")

        if node_name == "tools" and isinstance(chunk, ToolMessage):
            statuses = {
                "get_current_datetime": "Checking the current date and time...",
                "generate_image": "Generating an image...",
                "search_web": "Searching the web...",
            }
            status = statuses.get(chunk.name or "", "Using a tool...")
            yield "status", status

        if isinstance(chunk, ToolMessage):
            continue

        if not isinstance(chunk, (AIMessage, AIMessageChunk)):
            continue

        if getattr(chunk, "tool_calls", None):
            continue

        additional_data = getattr(chunk, "additional_kwargs", {}) or {}
        if additional_data.get("tool_calls"):
            continue

        text = extract_text(chunk.content)
        if text:
            yield "token", text
