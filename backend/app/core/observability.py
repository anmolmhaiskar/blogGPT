"""LangSmith tracing setup.

LangChain/LangGraph trace themselves automatically when certain environment variables are set
(`LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, ...). Our `.env` is read by `Settings`, not copied into
the process environment, so this function bridges the two: `Settings` stays the single source of
truth and the LangSmith SDK finds what it expects in `os.environ`.

Call it once at startup, before the first LLM call (the SDK caches what it reads).
"""

import logging
import os

from app.core.config import Settings

logger = logging.getLogger(__name__)


def configure_langsmith(settings: Settings) -> bool:
    """Turn LangSmith tracing on or off from settings. Returns True when tracing is active."""
    api_key = settings.langsmith_api_key.get_secret_value()
    enabled = settings.langsmith_tracing and bool(api_key)

    if settings.langsmith_tracing and not api_key:
        logger.warning("LANGSMITH_TRACING is on but LANGSMITH_API_KEY is empty: tracing disabled.")

    # Always set it, so a stray LANGSMITH_TRACING in the shell can't enable tracing behind our back.
    os.environ["LANGSMITH_TRACING"] = "true" if enabled else "false"
    if not enabled:
        return False

    os.environ["LANGSMITH_API_KEY"] = api_key
    os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
    if settings.langsmith_endpoint:
        os.environ["LANGSMITH_ENDPOINT"] = settings.langsmith_endpoint
    logger.info("LangSmith tracing enabled (project=%s)", settings.langsmith_project)
    return True
