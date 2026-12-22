"""One helper for every structured-output call in the blog writer (research and editing).

Structured output = the LLM fills in a Pydantic class instead of writing free text.
JS parallel: calling an API that must return JSON matching a zod schema, then `schema.parse`.
"""

import logging

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import BaseMessage
from pydantic import BaseModel, ValidationError

from app.blog.deps import StructuredLLM

logger = logging.getLogger(__name__)


async def ask_structured[SchemaT: BaseModel](
    llm: StructuredLLM,
    schema: type[SchemaT],
    messages: list[BaseMessage],
    what: str,
    *,
    error: type[Exception],
) -> SchemaT:
    """Return a `schema` object from the LLM. One retry if the JSON doesn't fit the schema.

    Any failure becomes `error("The AI couldn't {what}. Please try again.")`: a message safe
    to show the user. The real cause goes to the logs.
    """
    runnable = llm.with_structured_output(schema, method="function_calling").with_retry(
        retry_if_exception_type=(ValidationError, OutputParserException),
        stop_after_attempt=2,
    )
    try:
        result = await runnable.ainvoke(messages)
    except Exception as exc:
        logger.exception("blog: structured LLM call failed (%s)", what)
        raise error(f"The AI couldn't {what}. Please try again.") from exc
    if not isinstance(result, schema):
        raise error(f"The AI couldn't {what}. Please try again.")
    return result
