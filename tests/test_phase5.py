import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.agents import (
    code_generation_agent,
    code_review_agent,
    orchestrator,
    requirement_agent,
)
from app.agents.base import AgentError
from app.agents.registry import REAL_NODES
from app.database.db import init_db, make_engine
from app.database.models import FileKind, GeneratedFile
from app.schemas.code import CodeFile, CodeReview, GeneratedCode, ReviewIssue
from app.schemas.project import DevelopmentPlan, PlanTask, RequirementSpec
from app.tools import file_manager
from app.tools.file_manager import FileSafetyError
from app.tools.static_checks import check_files, check_source
from app.utils.paths import MAX_FILE_BYTES, MAX_FILES, safe_relative_path
from app.workflow.graph import build_graph
from app.workflow.runner import run_workflow
# Only the agents this phase's tests patch. Other nodes stay as fakes.
PHASE5_NODES = {
    "analyze_requirements": requirement_agent.analyze_requirements,
    "plan_project": orchestrator.plan_project,
    "generate_code": code_generation_agent.generate_code,
    "review_code": code_review_agent.review_code,
}
GOOD_CODE = '''"""PAN validator."""
import re

PATTERN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")


def is_valid_pan(value: str) -> bool:
    """Return True for a valid PAN."""
    if not isinstance(value, str):
        raise TypeError("value must be a string")
    return bool(PATTERN.match(value.strip().upper()))
'''

SPEC = RequirementSpec(
    project_title="PAN Validator",
    summary="Validate Indian PAN card numbers.",
    functional_requirements=["Return True if the string is a valid PAN"],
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


def _generated(files: dict[str, str]) -> GeneratedCode:
    return GeneratedCode(
        files=[CodeFile(path=p, content=c) for p, c in files.items()], notes=""
    )


def _patch_writer(monkeypatch, tmp_path):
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


# ---------- path safety ----------
@pytest.mark.parametrize(
    "bad",
    [
        "../x.py", "/x.py", "a/../b.py", "C:/x.py", "x\\y.py", "x.txt", "",
        "  ", ".hidden.py", "a//b.py", "con.py", "sp ace.py", "x.py ",
        "a" * 250 + ".py",
    ],
)
def test_safe_path_rejects(bad):
    with pytest.raises(ValueError):
        safe_relative_path(bad)


def test_safe_path_accepts():
    for good in ["main.py", "pkg/util.py", "my-mod_2.py"]:
        assert safe_relative_path(good) == good


# ---------- file manager ----------
def test_write_and_read_files(tmp_path):
    written = file_manager.write_files(
        1, {"a.py": "x = 1\n", "pkg/b.py": "y = 2\n"}, root=tmp_path
    )
    assert written == ["a.py", "pkg/b.py"]
    assert (tmp_path / "project_1" / "pkg" / "b.py").read_text() == "y = 2\n"
    assert file_manager.list_files(1, root=tmp_path) == ["a.py", "pkg/b.py"]
    assert file_manager.read_file(1, "a.py", root=tmp_path) == "x = 1\n"


def test_write_rejects_traversal_and_writes_nothing(tmp_path):
    with pytest.raises(FileSafetyError):
        file_manager.write_files(
            1, {"ok.py": "x = 1", "../evil.py": "x = 2"}, root=tmp_path
        )
    assert not (tmp_path / "project_1").exists()
    assert not (tmp_path / "evil.py").exists()


def test_write_rejects_oversize_and_too_many(tmp_path):
    with pytest.raises(FileSafetyError):
        file_manager.write_files(1, {"a.py": "x" * (MAX_FILE_BYTES + 1)}, root=tmp_path)
    many = {f"f{i}.py": "x = 1" for i in range(MAX_FILES + 1)}
    with pytest.raises(FileSafetyError):
        file_manager.write_files(1, many, root=tmp_path)


def test_write_rejects_bad_project_id_and_empty(tmp_path):
    with pytest.raises(FileSafetyError):
        file_manager.write_files(0, {"a.py": "x = 1"}, root=tmp_path)
    with pytest.raises(FileSafetyError):
        file_manager.write_files(1, {}, root=tmp_path)


def test_read_rejects_traversal(tmp_path):
    with pytest.raises(FileSafetyError):
        file_manager.read_file(1, "../secret.py", root=tmp_path)


def test_list_files_empty_when_project_missing(tmp_path):
    assert file_manager.list_files(5, root=tmp_path) == []


# ---------- static checks ----------
def test_clean_code_has_no_issues():
    assert check_source("a.py", GOOD_CODE) == []


def test_syntax_error_is_high():
    issues = check_source("a.py", "def f(:\n")
    assert issues[0]["severity"] == "high"
    assert "Syntax" in issues[0]["description"]


@pytest.mark.parametrize(
    "code",
    [
        "eval('1')",
        "exec('x = 1')",
        "import subprocess",
        "from subprocess import run",
        "import socket",
        "import os\nos.system('dir')",
        "import os\nos.remove('x')",
        "__import__('os')",
        "import requests",
    ],
)
def test_unsafe_patterns_are_high(code):
    assert any(i["severity"] == "high" for i in check_source("a.py", code))


def test_file_write_is_medium_not_high():
    issues = check_source("a.py", "open('x.txt', 'w')")
    assert {i["severity"] for i in issues} == {"medium"}


def test_safe_os_path_usage_is_allowed():
    assert check_source("a.py", "import os\nprint(os.path.join('a', 'b'))") == []


def test_check_files_covers_every_file():
    issues = check_files({"a.py": GOOD_CODE, "b.py": "import socket\n"})
    assert [i["file"] for i in issues] == ["b.py"]


# ---------- schemas ----------
def test_generated_code_rejects_duplicates_and_unsafe_paths():
    with pytest.raises(ValidationError):
        GeneratedCode(
            files=[CodeFile(path="a.py", content="x = 1"), CodeFile(path="a.py", content="x = 2")],
            notes="",
        )
    with pytest.raises(ValidationError):
        CodeFile(path="../a.py", content="x = 1")


def test_code_file_rejects_blank_content():
    with pytest.raises(ValidationError):
        CodeFile(path="a.py", content="   ")


def test_generated_code_rejects_too_many_files():
    files = [CodeFile(path=f"f{i}.py", content="x = 1") for i in range(MAX_FILES + 1)]
    with pytest.raises(ValidationError):
        GeneratedCode(files=files, notes="")


# ---------- review agent ----------
def test_static_failure_skips_llm(monkeypatch):
    def must_not_call(*args, **kwargs):
        raise AssertionError("LLM must not be called")

    monkeypatch.setattr(code_review_agent, "invoke_structured", must_not_call)
    update = code_review_agent.review_code(_state(files={"a.py": "import subprocess\n"}))
    assert update["review_passed"] is False
    assert update["review_rounds"] == 1
    assert any("subprocess" in issue for issue in update["review_issues"])


def _review(passed, issues=()):
    return lambda schema, system, user, **kw: CodeReview(
        passed=passed, summary="verdict", issues=list(issues)
    )


def test_review_passes(monkeypatch):
    monkeypatch.setattr(code_review_agent, "invoke_structured", _review(True))
    update = code_review_agent.review_code(
        _state(files={"a.py": GOOD_CODE}, spec=SPEC.model_dump(), review_rounds=2)
    )
    assert update["review_passed"] is True
    assert update["review_rounds"] == 3
    assert update["review_issues"] == []


def test_high_issue_overrides_llm_pass(monkeypatch):
    issue = ReviewIssue(
        severity="high", file="a.py", description="Crashes on empty input", suggestion="Guard it"
    )
    monkeypatch.setattr(code_review_agent, "invoke_structured", _review(True, [issue]))
    update = code_review_agent.review_code(
        _state(files={"a.py": GOOD_CODE}, spec=SPEC.model_dump())
    )
    assert update["review_passed"] is False


def test_failed_review_without_issues_still_gives_feedback(monkeypatch):
    monkeypatch.setattr(code_review_agent, "invoke_structured", _review(False))
    update = code_review_agent.review_code(
        _state(files={"a.py": GOOD_CODE}, spec=SPEC.model_dump())
    )
    assert update["review_passed"] is False
    assert len(update["review_issues"]) == 1


def test_review_requires_files():
    with pytest.raises(AgentError):
        code_review_agent.review_code(_state())


# ---------- code generation agent ----------
def test_codegen_writes_files(monkeypatch, tmp_path):
    monkeypatch.setattr(
        code_generation_agent,
        "invoke_structured",
        lambda schema, system, user, **kw: _generated({"pan_validator.py": GOOD_CODE}),
    )
    _patch_writer(monkeypatch, tmp_path)
    update = code_generation_agent.generate_code(
        _state(spec=SPEC.model_dump(), plan=PLAN.model_dump())
    )
    assert update["files"] == {"pan_validator.py": GOOD_CODE}
    assert update["code_generations"] == 1
    assert (tmp_path / "project_1" / "pan_validator.py").exists()
    assert update["workspace_path"].endswith("project_1")


def test_codegen_rejects_files_that_do_not_match_plan(monkeypatch, tmp_path):
    monkeypatch.setattr(
        code_generation_agent,
        "invoke_structured",
        lambda schema, system, user, **kw: _generated(
            {"pan_validator.py": GOOD_CODE, "extra.py": "x = 1"}
        ),
    )
    _patch_writer(monkeypatch, tmp_path)
    with pytest.raises(AgentError):
        code_generation_agent.generate_code(
            _state(spec=SPEC.model_dump(), plan=PLAN.model_dump())
        )
    assert not (tmp_path / "project_1").exists()


def test_codegen_sends_review_feedback_and_previous_code(monkeypatch, tmp_path):
    prompts = []

    def capture(schema, system, user, **kw):
        prompts.append(user)
        return _generated({"pan_validator.py": GOOD_CODE})

    monkeypatch.setattr(code_generation_agent, "invoke_structured", capture)
    _patch_writer(monkeypatch, tmp_path)
    update = code_generation_agent.generate_code(
        _state(
            spec=SPEC.model_dump(),
            plan=PLAN.model_dump(),
            files={"pan_validator.py": "old = 1\n"},
            review_issues=["[medium] pan_validator.py: handle lowercase. Suggestion: upper()"],
            code_generations=1,
        )
    )
    assert "handle lowercase" in prompts[0]
    assert "old = 1" in prompts[0]
    assert update["code_generations"] == 2


def test_codegen_requires_spec_and_plan():
    with pytest.raises(AgentError):
        code_generation_agent.generate_code(_state())


# ---------- graph integration (fake LLM) ----------
def _patch_all_agents(monkeypatch, tmp_path, fake_invoke):
    for module in (
        requirement_agent,
        orchestrator,
        code_generation_agent,
        code_review_agent,
    ):
        monkeypatch.setattr(module, "invoke_structured", fake_invoke)
    _patch_writer(monkeypatch, tmp_path)


def test_graph_review_feedback_loop(monkeypatch, tmp_path):
    prompts = []
    reviews = [
        CodeReview(
            passed=False,
            summary="needs work",
            issues=[
                ReviewIssue(
                    severity="medium",
                    file="pan_validator.py",
                    description="Lowercase input not handled",
                    suggestion="Upper-case first",
                )
            ],
        ),
        CodeReview(passed=True, summary="good", issues=[]),
    ]

    def fake_invoke(schema, system, user, **kw):
        if schema is RequirementSpec:
            return SPEC
        if schema is DevelopmentPlan:
            return PLAN
        if schema is GeneratedCode:
            prompts.append(user)
            return _generated({"pan_validator.py": GOOD_CODE})
        if schema is CodeReview:
            return reviews.pop(0)
        raise AssertionError(f"unexpected schema {schema}")

    _patch_all_agents(monkeypatch, tmp_path, fake_invoke)
    final = build_graph(nodes=PHASE5_NODES).invoke(
        _state(), config={"recursion_limit": 60}
    )
    assert final["code_generations"] == 2
    assert final["review_rounds"] == 2
    assert "Lowercase input not handled" not in prompts[0]
    assert "Lowercase input not handled" in prompts[1]
    assert final["workspace_path"].endswith("project_1")
    assert final["status"] == "completed"  # tests are still simulated


def test_graph_static_check_blocks_unsafe_code(monkeypatch, tmp_path):
    codes = ["import subprocess\nsubprocess.run(['dir'])\n", GOOD_CODE]
    llm_reviews = [CodeReview(passed=True, summary="good", issues=[])]

    def fake_invoke(schema, system, user, **kw):
        if schema is RequirementSpec:
            return SPEC
        if schema is DevelopmentPlan:
            return PLAN
        if schema is GeneratedCode:
            return _generated({"pan_validator.py": codes.pop(0)})
        if schema is CodeReview:
            return llm_reviews.pop(0)
        raise AssertionError(f"unexpected schema {schema}")

    _patch_all_agents(monkeypatch, tmp_path, fake_invoke)
    final = build_graph(nodes=PHASE5_NODES).invoke(
        _state(), config={"recursion_limit": 60}
    )
    assert final["code_generations"] == 2
    assert final["review_rounds"] == 2
    assert llm_reviews == []  # the LLM was consulted only once (round 2)
    assert final["status"] == "completed"


# ---------- runner persistence ----------
def _factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def test_runner_persists_files_written_by_real_agent(tmp_path):
    factory = _factory()

    def fake_codegen(state):
        return {
            "files": {"calc.py": GOOD_CODE},
            "code_generations": 1,
            "workspace_path": str(tmp_path),
            "log": [],
        }

    run_workflow(
        "Demo", "Build calc", max_attempts=3,
        nodes={"generate_code": fake_codegen}, session_factory=factory,
    )
    with factory() as session:
        rows = session.scalars(select(GeneratedFile)).all()
        assert [(r.path, r.kind) for r in rows] == [("calc.py", FileKind.SOURCE)]


def test_runner_does_not_persist_simulated_files():
    factory = _factory()
    run_workflow("Demo", "Build calc", max_attempts=3, session_factory=factory)
    with factory() as session:
        assert session.scalars(select(GeneratedFile)).all() == []