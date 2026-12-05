import pytest
from langchain_core.exceptions import OutputParserException

from app.agents import base
from app.agents.base import AgentError, invoke_structured
from app.schemas.project import RequirementSpec

SPEC = RequirementSpec(
    project_title="PAN Validator",
    summary="Validate PAN numbers.",
    functional_requirements=["Return True for a valid PAN"],
    non_functional_requirements=[],
    missing_or_ambiguous=[],
    assumptions=[],
    expected_behaviour=[],
    edge_cases=[],
)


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


def _parser_error():
    return OutputParserException(
        "Failed to parse X from completion {...}. Got: 1 validation error for X\n"
        "  Value error, missing test categories: boundary [type=value_error]\n"
        "For troubleshooting, visit: https://example.com"
    )


def test_parser_error_is_retried_with_feedback(monkeypatch):
    fake = ScriptedLLM([_parser_error(), SPEC])
    monkeypatch.setattr(base, "get_llm", lambda max_tokens=4096: fake)
    result = invoke_structured(RequirementSpec, "system", "user", attempts=2)
    assert result.project_title == "PAN Validator"
    assert len(fake.seen) == 2
    feedback = fake.seen[1][-1][1]
    assert "rejected" in feedback and "missing test categories: boundary" in feedback
    assert "troubleshooting" not in feedback


def test_parser_errors_exhaust_attempts(monkeypatch):
    fake = ScriptedLLM([_parser_error(), _parser_error()])
    monkeypatch.setattr(base, "get_llm", lambda max_tokens=4096: fake)
    with pytest.raises(AgentError) as info:
        invoke_structured(RequirementSpec, "system", "user", attempts=2)
    assert "boundary" in str(info.value)
    assert len(fake.seen) == 2


def test_real_llm_is_blocked_inside_tests():
    with pytest.raises(pytest.fail.Exception):
        base.get_llm()