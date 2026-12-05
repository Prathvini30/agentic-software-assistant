import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.agents import (
    code_generation_agent,
    code_review_agent,
    orchestrator,
    requirement_agent,
    test_generation_agent,
)
from app.agents.base import AgentError
from app.agents.registry import REAL_NODES
from app.database.db import init_db, make_engine
from app.database.models import (
    FileKind,
    GeneratedFile,
    TestCaseRecord,
    TestCategory,
)
from app.schemas.code import CodeFile, CodeReview, GeneratedCode
from app.schemas.project import DevelopmentPlan, PlanTask, RequirementSpec
from app.schemas.testing import GeneratedTestFile, GeneratedTests, PlannedCase
from app.tools import file_manager
from app.tools.analyze_tests import check_test_files, defined_test_names
from app.workflow.graph import build_graph
from app.workflow.runner import run_workflow
# Only the agents this phase's tests patch. Other nodes stay as fakes.
NODES_WITHOUT_SANDBOX = {
    "analyze_requirements": requirement_agent.analyze_requirements,
    "plan_project": orchestrator.plan_project,
    "generate_code": code_generation_agent.generate_code,
    "review_code": code_review_agent.review_code,
    "generate_tests": test_generation_agent.generate_tests,
}
SOURCE = '''"""PAN validator."""


def is_valid_pan(value: str) -> bool:
    if not isinstance(value, str):
        raise TypeError("value must be a string")
    return len(value) == 10
'''

TEST_CODE = '''import pytest
from pan_validator import is_valid_pan


def test_valid_pan():
    assert is_valid_pan("ABCDE1234F") is True


def test_non_string_raises():
    with pytest.raises(TypeError):
        is_valid_pan(123)


def test_wrong_length_is_invalid():
    assert is_valid_pan("ABCDE1234") is False
'''

SPEC = RequirementSpec(
    project_title="PAN Validator",
    summary="Validate Indian PAN card numbers.",
    functional_requirements=["Return True if the string is a valid PAN"],
    non_functional_requirements=["Clear error handling"],
    missing_or_ambiguous=[],
    assumptions=[],
    expected_behaviour=["ABCDE1234F -> True"],
    edge_cases=["wrong length"],
)

PLAN = DevelopmentPlan(
    planned_files=["pan_validator.py"],
    tasks=[
        PlanTask(
            title="Implement validator",
            description="Write the function",
            assigned_agent="code_generation",
        )
    ],
    notes="",
)

CASES = [
    PlannedCase(name="test_valid_pan", category="positive", file="test_pan.py", description="valid PAN"),
    PlannedCase(name="test_non_string_raises", category="negative", file="test_pan.py", description="TypeError"),
    PlannedCase(name="test_wrong_length_is_invalid", category="boundary", file="test_pan.py", description="short input"),
]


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


def _gen(files=None, cases=None) -> GeneratedTests:
    files = files or {"test_pan.py": TEST_CODE}
    return GeneratedTests(
        files=[GeneratedTestFile(path=p, content=c) for p, c in files.items()],
        cases=cases or CASES,
    )


def _patch_writer(monkeypatch, tmp_path):
    monkeypatch.setattr(
        test_generation_agent,
        "write_files",
        lambda pid, files: file_manager.write_files(pid, files, root=tmp_path),
    )


# ---------- schemas ----------
def test_file_must_be_at_root_and_prefixed():
    for bad in ["pan_tests.py", "sub/test_a.py", "../test_a.py", "test_a.txt"]:
        with pytest.raises(ValidationError):
            GeneratedTestFile(path=bad, content="def test_x(): assert 1")


def test_schema_requires_all_categories():
    with pytest.raises(ValidationError):
        _gen(cases=CASES[:2])  # no boundary case


def test_schema_rejects_unknown_file_duplicates_and_bad_names():
    ghost = PlannedCase(name="test_x", category="positive", file="nope.py", description="x")
    with pytest.raises(ValidationError):
        _gen(cases=CASES + [ghost])
    with pytest.raises(ValidationError):
        _gen(cases=CASES + [CASES[0]])
    with pytest.raises(ValidationError):
        PlannedCase(name="check_it", category="positive", file="test_pan.py", description="x")
    with pytest.raises(ValidationError):
        GeneratedTests(files=[], cases=CASES)


# ---------- analysis ----------
def test_defined_test_names():
    assert defined_test_names(TEST_CODE) == {
        "test_valid_pan",
        "test_non_string_raises",
        "test_wrong_length_is_invalid",
    }
    assert defined_test_names("def broken(:") == set()
    assert defined_test_names("def testable(): pass") == set()


def test_good_tests_have_no_problems():
    assert check_test_files({"test_pan.py": TEST_CODE}, ["pan_validator.py"]) == []


def test_unknown_import_is_flagged():
    code = "import numpy\n\n\ndef test_a():\n    assert numpy\n"
    problems = check_test_files({"test_a.py": code}, ["pan_validator.py"])
    assert any("numpy" in p for p in problems)


def test_project_module_and_stdlib_imports_are_allowed():
    code = "import math\nfrom pkg.util import f\n\n\ndef test_a():\n    assert math.pi and f\n"
    assert check_test_files({"test_a.py": code}, ["pkg/util.py"]) == []


def test_relative_import_is_flagged():
    code = "from . import x\n\n\ndef test_a():\n    assert x\n"
    assert any("relative" in p for p in check_test_files({"test_a.py": code}, []))


def test_missing_or_fake_assertions_are_flagged():
    no_assert = "def test_a():\n    x = 1\n"
    fake = "def test_a():\n    assert True\n"
    for code in (no_assert, fake):
        problems = check_test_files({"test_a.py": code}, [])
        assert any("no real assertion" in p for p in problems)


def test_pytest_raises_counts_as_assertion():
    code = "import pytest\n\n\ndef test_a():\n    with pytest.raises(ValueError):\n        int('x')\n"
    assert check_test_files({"test_a.py": code}, []) == []


def test_file_without_tests_and_syntax_errors_are_flagged():
    assert any("no test functions" in p for p in check_test_files({"test_a.py": "x = 1\n"}, []))
    assert any("syntax" in p for p in check_test_files({"test_a.py": "def test_a(:\n"}, []))


def test_unsafe_code_in_tests_is_flagged():
    code = "import subprocess\n\n\ndef test_a():\n    assert subprocess\n"
    assert check_test_files({"test_a.py": code}, [])


# ---------- agent ----------
def test_agent_writes_tests_and_cases(monkeypatch, tmp_path):
    monkeypatch.setattr(
        test_generation_agent, "invoke_structured", lambda *a, **k: _gen()
    )
    _patch_writer(monkeypatch, tmp_path)
    update = test_generation_agent.generate_tests(
        _state(spec=SPEC.model_dump(), files={"pan_validator.py": SOURCE})
    )
    assert update["tests_written"] is True
    assert update["test_files"] == {"test_pan.py": TEST_CODE}
    assert len(update["test_cases"]) == 3
    assert (tmp_path / "project_1" / "test_pan.py").exists()
    assert "1 positive, 1 negative, 1 boundary" in update["log"][0]


def test_agent_retries_with_feedback_on_mismatch(monkeypatch, tmp_path):
    ghost = PlannedCase(
        name="test_ghost", category="negative", file="test_pan.py", description="not real"
    )
    answers = [_gen(cases=CASES + [ghost]), _gen()]
    prompts = []

    def fake(schema, system, user, **kwargs):
        prompts.append(user)
        return answers.pop(0)

    monkeypatch.setattr(test_generation_agent, "invoke_structured", fake)
    _patch_writer(monkeypatch, tmp_path)
    update = test_generation_agent.generate_tests(
        _state(spec=SPEC.model_dump(), files={"pan_validator.py": SOURCE})
    )
    assert len(prompts) == 2
    assert "rejected" in prompts[1] and "test_ghost" in prompts[1]
    assert len(update["test_cases"]) == 3


def test_agent_rejects_unlisted_test_functions(monkeypatch, tmp_path):
    monkeypatch.setattr(
        test_generation_agent, "invoke_structured", lambda *a, **k: _gen(cases=CASES[:2] + [
            PlannedCase(name="test_valid_pan", category="boundary", file="test_pan.py", description="dup")
        ][:0] + [CASES[2]])
    )
    _patch_writer(monkeypatch, tmp_path)
    # all 3 cases ARE listed here, so this must succeed
    assert test_generation_agent.generate_tests(
        _state(spec=SPEC.model_dump(), files={"pan_validator.py": SOURCE})
    )["tests_written"]

    extra_code = TEST_CODE + "\n\ndef test_extra():\n    assert 1 == 1\n"
    monkeypatch.setattr(
        test_generation_agent, "invoke_structured", lambda *a, **k: _gen(files={"test_pan.py": extra_code})
    )
    with pytest.raises(AgentError):
        test_generation_agent.generate_tests(
            _state(spec=SPEC.model_dump(), files={"pan_validator.py": SOURCE})
        )


def test_agent_rejects_invalid_tests_after_two_attempts(monkeypatch, tmp_path):
    bad_code = "import numpy\n\n\ndef test_valid_pan():\n    assert numpy\n"
    calls = []

    def fake(*args, **kwargs):
        calls.append(1)
        return _gen(files={"test_pan.py": bad_code})

    monkeypatch.setattr(test_generation_agent, "invoke_structured", fake)
    _patch_writer(monkeypatch, tmp_path)
    with pytest.raises(AgentError):
        test_generation_agent.generate_tests(
            _state(spec=SPEC.model_dump(), files={"pan_validator.py": SOURCE})
        )
    assert len(calls) == 2
    assert not (tmp_path / "project_1").exists()


def test_agent_requires_spec_and_code():
    with pytest.raises(AgentError):
        test_generation_agent.generate_tests(_state())
    with pytest.raises(AgentError):
        test_generation_agent.generate_tests(_state(spec=SPEC.model_dump()))


# ---------- graph integration (fake LLM) ----------
def test_full_graph_with_real_nodes(monkeypatch, tmp_path):
    def fake_invoke(schema, system, user, **kwargs):
        if schema is RequirementSpec:
            return SPEC
        if schema is DevelopmentPlan:
            return PLAN
        if schema is GeneratedCode:
            return GeneratedCode(
                files=[CodeFile(path="pan_validator.py", content=SOURCE)], notes=""
            )
        if schema is CodeReview:
            return CodeReview(passed=True, summary="good", issues=[])
        if schema is GeneratedTests:
            return _gen()
        raise AssertionError(f"unexpected schema {schema}")

    for module in (
        requirement_agent,
        orchestrator,
        code_generation_agent,
        code_review_agent,
        test_generation_agent,
    ):
        monkeypatch.setattr(module, "invoke_structured", fake_invoke)
    monkeypatch.setattr(
        code_generation_agent,
        "write_files",
        lambda pid, files: file_manager.write_files(pid, files, root=tmp_path),
    )
    monkeypatch.setattr(
        code_generation_agent,
        "project_dir",
        lambda pid: file_manager.project_dir(pid, root=tmp_path),
    )
    _patch_writer(monkeypatch, tmp_path)

    final = build_graph(nodes=NODES_WITHOUT_SANDBOX).invoke(_state(), config={"recursion_limit": 60})
    assert final["tests_written"] is True
    assert set(final["test_files"]) == {"test_pan.py"}
    assert (tmp_path / "project_1" / "pan_validator.py").exists()
    assert (tmp_path / "project_1" / "test_pan.py").exists()
    assert final["status"] == "completed"  # test EXECUTION is still simulated


# ---------- runner persistence ----------
def _factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def test_runner_persists_real_tests_and_cases():
    factory = _factory()

    def fake_tests(state):
        return {
            "test_files": {"test_pan.py": TEST_CODE},
            "test_cases": [c.model_dump() for c in CASES],
            "tests_written": True,
            "log": [],
        }

    run_workflow(
        "Demo", "Build it", max_attempts=3,
        nodes={"generate_tests": fake_tests}, session_factory=factory,
    )
    with factory() as session:
        files = session.scalars(
            select(GeneratedFile).where(GeneratedFile.kind == FileKind.TEST)
        ).all()
        assert [f.path for f in files] == ["test_pan.py"]
        cases = session.scalars(select(TestCaseRecord)).all()
        assert sorted(c.category.value for c in cases) == ["boundary", "negative", "positive"]
        assert all(c.file_id == files[0].id for c in cases)
        assert TestCategory.POSITIVE in {c.category for c in cases}


def test_runner_does_not_persist_simulated_tests():
    factory = _factory()
    run_workflow("Demo", "Build it", max_attempts=3, session_factory=factory)
    with factory() as session:
        assert session.scalars(select(TestCaseRecord)).all() == []
        assert session.scalars(select(GeneratedFile)).all() == []