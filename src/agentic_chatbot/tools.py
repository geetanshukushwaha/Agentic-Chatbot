"""Small external tools available to the LangGraph agent."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langchain_tavily import TavilySearch

from .image_generation import generate_cloudflare_image, record_generated_image


load_dotenv()


tavily_search = TavilySearch(
    max_results=3,
    topic="general",
    search_depth="basic",
)


@tool
def get_current_datetime() -> str:
    """Get the current date and time in India Standard Time (Asia/Kolkata)."""
    return datetime.now(ZoneInfo("Asia/Kolkata")).strftime(
        "%A, %B %d, %Y at %I:%M:%S %p IST"
    )


@tool
def search_web(query: str) -> str:
    """Search the live web for current facts, news, prices, and recent events."""
    results = tavily_search.invoke({"query": query})
    return json.dumps(results, ensure_ascii=False)


@tool
def generate_image(prompt: str, config: RunnableConfig) -> str:
    """Generate an image when the user explicitly asks to create, draw, or generate one.

    Expand vague requests into a clear subject and composition. Default to detailed,
    photorealistic imagery; preserve a different visual style when the user explicitly
    requests one.
    """
    clean_prompt = prompt.strip()
    if not clean_prompt:
        raise ValueError("An image prompt cannot be blank.")
    if len(clean_prompt) > 2_000:
        raise ValueError("Image prompts must be 2,000 characters or fewer.")

    image = generate_cloudflare_image(clean_prompt)
    configurable = config.get("configurable")
    record_generated_image(
        image,
        configurable.get("image_sink_id") if configurable else None,
    )
    return (
        "The image was generated successfully and will be displayed in the chat. "
        "Briefly introduce it to the user."
    )


WEB_TOOLS = [search_web]
AGENT_TOOLS = [get_current_datetime, generate_image, *WEB_TOOLS]
