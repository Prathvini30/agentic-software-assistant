import pytest
from langchain_core.exceptions import OutputParserException
from pydantic import BaseModel

from app.agents import base
from app.agents.base import AgentError, invoke_structured


class Answer(BaseModel):
    title: str
    count: int


ANSWER = Answer(title="ok", count=1)


class ScriptedLLM:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.seen = []

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        self.seen.append(list(messages))
        output = self.outputs.pop(0)
        if isinstance(output, Exception):
            raise output
        return output


def _use(monkeypatch, fake):
    monkeypatch.setattr(base, "get_llm", lambda max_tokens=4096: fake)


def _parser_error():
    return OutputParserException(
        "Failed to parse Answer from completion {...}. Got: 1 validation error for Answer\n"
        "  Value error, count must be positive [type=value_error]\n"
        "For troubleshooting, visit: https://example.com"
    )


def test_valid_output_is_returned(monkeypatch):
    fake = ScriptedLLM([ANSWER])
    _use(monkeypatch, fake)
    assert invoke_structured(Answer, "system", "user").title == "ok"
    assert len(fake.seen) == 1


def test_invalid_output_is_retried(monkeypatch):
    fake = ScriptedLLM([None, ANSWER])
    _use(monkeypatch, fake)
    assert invoke_structured(Answer, "system", "user", attempts=2).count == 1
    assert len(fake.seen) == 2


def test_llm_errors_are_wrapped_and_not_retried(monkeypatch):
    fake = ScriptedLLM([RuntimeError("429 rate limit"), ANSWER])
    _use(monkeypatch, fake)
    with pytest.raises(AgentError) as info:
        invoke_structured(Answer, "system", "user")
    assert "429" in str(info.value)
    assert len(fake.seen) == 1


def test_parser_error_is_retried_with_feedback(monkeypatch):
    fake = ScriptedLLM([_parser_error(), ANSWER])
    _use(monkeypatch, fake)
    result = invoke_structured(Answer, "system", "user", attempts=2)
    assert result.title == "ok"
    assert len(fake.seen) == 2
    feedback = fake.seen[1][-1][1]
    assert "rejected" in feedback and "count must be positive" in feedback
    assert "troubleshooting" not in feedback


def test_parser_errors_exhaust_attempts(monkeypatch):
    fake = ScriptedLLM([_parser_error(), _parser_error()])
    _use(monkeypatch, fake)
    with pytest.raises(AgentError) as info:
        invoke_structured(Answer, "system", "user", attempts=2)
    assert "count must be positive" in str(info.value)
    assert len(fake.seen) == 2


def test_real_llm_is_blocked_inside_tests():
    with pytest.raises(pytest.fail.Exception):
        base.get_llm()