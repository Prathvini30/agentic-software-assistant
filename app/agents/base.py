"""Shared helper for agents that need structured output from the LLM."""
import logging
from typing import TypeVar

from langchain_core.exceptions import OutputParserException
from pydantic import BaseModel, ValidationError

from app.utils.llm import get_llm

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

MAX_PROBLEM_CHARS = 400


class AgentError(RuntimeError):
    """Raised when an agent cannot produce a valid result."""


def _parse_problem(exc: Exception) -> str:
    """Boil a long parser error down to the validation message."""
    text = str(exc)
    marker = text.rfind("Got:")
    tail = text[marker + 4 :] if marker != -1 else text
    lines = [
        line.strip()
        for line in tail.splitlines()
        if line.strip() and not line.strip().startswith(("For further", "For troubleshooting"))
    ]
    return " ".join(lines)[:MAX_PROBLEM_CHARS] or "invalid output"


def invoke_structured(
    schema: type[T],
    system: str,
    user: str,
    max_tokens: int = 4096,
    attempts: int = 2,
) -> T:
    """Ask the LLM for output matching `schema`.

    - Output that fails validation is retried up to `attempts` times, and the
      model is told what was wrong.
    - Transport problems (timeout, auth, rate limit) are NOT retried here: the
      client already retries a limited number of times. They become AgentError.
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
            problem = None
        except OutputParserException as exc:
            raw = None
            problem = _parse_problem(exc)
        except Exception as exc:  # noqa: BLE001
            raise AgentError(f"LLM call failed: {exc}") from exc

        if problem is None:
            try:
                return schema.model_validate(raw)
            except ValidationError as exc:
                errors = exc.errors()
                problem = errors[0].get("msg", "invalid output") if errors else "invalid output"

        last_problem = problem
        logger.warning(
            "Attempt %d/%d: invalid %s output: %s", attempt, attempts, schema.__name__, problem
        )
        messages = messages + [
            (
                "human",
                f"Your previous answer was rejected: {problem}. "
                "Return a corrected, complete answer that satisfies the schema.",
            )
        ]

    raise AgentError(
        f"LLM did not return a valid {schema.__name__} after {attempts} attempt(s): {last_problem}"
    )