import pytest
from pydantic import ValidationError

from app.agents import base, orchestrator, requirement_agent
from app.agents.base import AgentError, invoke_structured
from app.agents.registry import REAL_NODES
from app.schemas.project import DevelopmentPlan, PlanTask, RequirementSpec
from app.workflow.graph import build_graph
# Only the agents this phase's tests patch. Other nodes stay as fakes.
NODES_WITHOUT_SANDBOX = {
    "analyze_requirements": requirement_agent.analyze_requirements,
    "plan_project": orchestrator.plan_project,
}
SPEC = RequirementSpec(
    project_title="PAN Validator",
    summary="Validate Indian PAN card numbers.",
    functional_requirements=["Accept a string and return True if it is a valid PAN"],
    non_functional_requirements=["Clear error handling"],
    missing_or_ambiguous=["Should lowercase input be accepted?"],
    assumptions=["Input is trimmed and upper-cased first"],
    expected_behaviour=["ABCDE1234F -> True"],
    edge_cases=["empty string", "wrong length"],
)

PLAN = DevelopmentPlan(
    planned_files=["pan_validator.py"],
    tasks=[
        PlanTask(
            title="Implement validator",
            description="Write the validation function",
            assigned_agent="code_generation",
        )
    ],
    notes="",
)


def _state(**overrides):
    state = {
        "project_id": 1,
        "project_name": "Demo",
        "requirement_text": "Validate PAN numbers",
        "language": "python",
        "max_attempts": 3,
        "sim": {},
    }
    state.update(overrides)
    return state


class FakeLLM:
    """Stands in for the real model. Returns the queued outputs one by one."""

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = 0

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        self.calls += 1
        output = self.outputs.pop(0)
        if isinstance(output, Exception):
            raise output
        return output


def _use_fake_llm(monkeypatch, fake):
    monkeypatch.setattr(base, "get_llm", lambda max_tokens=4096: fake)


def _fake_invoke(schema, system, user, **kwargs):
    return SPEC if schema is RequirementSpec else PLAN


# ---------- schemas ----------
def test_spec_requires_functional_requirements():
    with pytest.raises(ValidationError):
        RequirementSpec(
            project_title="X",
            summary="Y",
            functional_requirements=["  "],
            non_functional_requirements=[],
            missing_or_ambiguous=[],
            assumptions=[],
            expected_behaviour=[],
            edge_cases=[],
        )


@pytest.mark.parametrize(
    "bad_path",
    ["../evil.py", "/etc/passwd", "C:/x.py", "a/../../b.py", "notes.txt", "sub\\x.py"],
)
def test_plan_rejects_unsafe_paths(bad_path):
    with pytest.raises(ValidationError):
        DevelopmentPlan(planned_files=[bad_path], tasks=PLAN.tasks, notes="")


def test_plan_accepts_safe_paths():
    plan = DevelopmentPlan(
        planned_files=["pan_validator.py", "pkg/util.py"], tasks=PLAN.tasks, notes=""
    )
    assert plan.planned_files == ["pan_validator.py", "pkg/util.py"]


def test_plan_requires_tasks_and_files():
    with pytest.raises(ValidationError):
        DevelopmentPlan(planned_files=[], tasks=PLAN.tasks, notes="")
    with pytest.raises(ValidationError):
        DevelopmentPlan(planned_files=["a.py"], tasks=[], notes="")


# ---------- invoke_structured ----------
def test_invoke_structured_returns_model(monkeypatch):
    fake = FakeLLM([SPEC])
    _use_fake_llm(monkeypatch, fake)
    result = invoke_structured(RequirementSpec, "system", "user")
    assert result.project_title == "PAN Validator"
    assert fake.calls == 1


def test_invoke_structured_retries_on_invalid_output(monkeypatch):
    fake = FakeLLM([None, SPEC])
    _use_fake_llm(monkeypatch, fake)
    result = invoke_structured(RequirementSpec, "system", "user", attempts=2)
    assert result.project_title == "PAN Validator"
    assert fake.calls == 2


def test_invoke_structured_raises_after_attempts(monkeypatch):
    fake = FakeLLM([None, None])
    _use_fake_llm(monkeypatch, fake)
    with pytest.raises(AgentError):
        invoke_structured(RequirementSpec, "system", "user", attempts=2)
    assert fake.calls == 2


def test_invoke_structured_wraps_llm_errors_without_retrying(monkeypatch):
    fake = FakeLLM([RuntimeError("429 rate limit"), SPEC])
    _use_fake_llm(monkeypatch, fake)
    with pytest.raises(AgentError) as info:
        invoke_structured(RequirementSpec, "system", "user")
    assert "429" in str(info.value)
    assert fake.calls == 1


# ---------- agents ----------
def test_requirement_agent_returns_spec(monkeypatch):
    monkeypatch.setattr(requirement_agent, "invoke_structured", _fake_invoke)
    update = requirement_agent.analyze_requirements(_state())
    assert update["spec"]["project_title"] == "PAN Validator"
    assert "requirement_agent" in update["log"][0]


def test_requirement_agent_rejects_bad_input(monkeypatch):
    monkeypatch.setattr(requirement_agent, "invoke_structured", _fake_invoke)
    with pytest.raises(AgentError):
        requirement_agent.analyze_requirements(_state(requirement_text="   "))
    with pytest.raises(AgentError):
        requirement_agent.analyze_requirements(_state(requirement_text="x" * 6000))


def test_planner_requires_spec():
    with pytest.raises(AgentError):
        orchestrator.plan_project(_state())


def test_planner_returns_plan(monkeypatch):
    monkeypatch.setattr(orchestrator, "invoke_structured", _fake_invoke)
    update = orchestrator.plan_project(_state(spec=SPEC.model_dump()))
    assert update["plan"]["planned_files"] == ["pan_validator.py"]
    assert update["tasks"] == ["Implement validator"]


# ---------- graph with real nodes (fake LLM) ----------
def test_graph_with_real_nodes_end_to_end(monkeypatch):
    monkeypatch.setattr(requirement_agent, "invoke_structured", _fake_invoke)
    monkeypatch.setattr(orchestrator, "invoke_structured", _fake_invoke)
    final = build_graph(nodes=NODES_WITHOUT_SANDBOX).invoke(
        _state(), config={"recursion_limit": 60}
    )
    assert final["spec"]["project_title"] == "PAN Validator"
    assert final["plan"]["planned_files"] == ["pan_validator.py"]
    assert final["status"] == "completed"  # downstream agents are still fake


def test_graph_stops_safely_when_analysis_fails(monkeypatch):
    def failing(schema, system, user, **kwargs):
        raise AgentError("LLM call failed: timeout")

    monkeypatch.setattr(requirement_agent, "invoke_structured", failing)
    final = build_graph(nodes=NODES_WITHOUT_SANDBOX).invoke(
        _state(), config={"recursion_limit": 60}
    )
    assert final["status"] == "failed"
    assert "timeout" in final["error"]
    assert "plan" not in final