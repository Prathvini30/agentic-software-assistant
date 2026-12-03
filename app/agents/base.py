"""Shared helper for agents that need structured output from the LLM."""
import logging
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from app.utils.llm import get_llm

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class AgentError(RuntimeError):
    """Raised when an agent cannot produce a valid result."""


def invoke_structured(
    schema: type[T],
    system: str,
    user: str,
    max_tokens: int = 4096,
    attempts: int = 2,
) -> T:
    """Ask the LLM for output matching `schema`.

    - Transport problems (timeout, auth, rate limit) are NOT retried here: the
      client already retries a limited number of times. They become AgentError.
    - Output that fails validation is retried up to `attempts` times.
    """
    try:
        llm = get_llm(max_tokens=max_tokens).with_structured_output(schema)
    except Exception as exc:  # noqa: BLE001
        raise AgentError(f"Could not set up the LLM: {exc}") from exc

    messages = [("system", system), ("human", user)]
    last_problem = "no output"

    for attempt in range(1, attempts + 1):
        try:
            raw = llm.invoke(messages)
        except Exception as exc:  # noqa: BLE001
            raise AgentError(f"LLM call failed: {exc}") from exc

        try:
            return schema.model_validate(raw)
        except ValidationError as exc:
            last_problem = exc.errors()[0].get("msg", "invalid output") if exc.errors() else "invalid output"
            logger.warning(
                "Attempt %d/%d: invalid %s output: %s",
                attempt,
                attempts,
                schema.__name__,
                last_problem,
            )

    raise AgentError(
        f"LLM did not return a valid {schema.__name__} after {attempts} attempt(s): {last_problem}"
    )