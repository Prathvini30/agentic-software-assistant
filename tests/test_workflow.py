import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.database.db import init_db, make_engine
from app.database.models import AgentRun, AgentStatus, Project, ProjectStatus
from app.workflow.graph import build_graph
from app.workflow.routing import (
    all_tests_passed,
    final_outcome,
    route_after_review,
    route_after_testing,
)
from app.workflow.runner import run_workflow


def _initial(**overrides):
    state = {
        "project_id": 1,
        "project_name": "Demo",
        "requirement_text": "Build a calculator",
        "language": "python",
        "max_attempts": 3,
        "sim": {},
    }
    state.update(overrides)
    return state


def _run(**overrides):
    return build_graph().invoke(_initial(**overrides), config={"recursion_limit": 60})


# ---------- pure routing tests ----------
def test_all_tests_passed_requires_real_results():
    assert not all_tests_passed({})
    assert not all_tests_passed({"test_result": {"total": 0, "failed": 0, "errors": 0}})
    assert not all_tests_passed({"test_result": {"total": 5, "failed": 1, "errors": 0}})
    assert not all_tests_passed({"test_result": {"total": 5, "failed": 0, "errors": 1}})
    assert all_tests_passed({"test_result": {"total": 5, "failed": 0, "errors": 0}})


def test_route_after_review():
    assert route_after_review({"error": "x"}) == "report"
    assert route_after_review({"review_passed": True}) == "generate_tests"
    assert (
        route_after_review({"review_passed": True, "test_files": {"t.py": ""}})
        == "run_tests"
    )
    assert (
        route_after_review({"review_passed": False, "review_rounds": 1, "max_attempts": 3})
        == "generate_code"
    )
    assert (
        route_after_review({"review_passed": False, "review_rounds": 3, "max_attempts": 3})
        == "report"
    )


def test_route_after_testing():
    ok = {"total": 5, "failed": 0, "errors": 0}
    bad = {"total": 5, "failed": 2, "errors": 0}
    assert route_after_testing({"test_result": ok}) == "report"
    assert route_after_testing({"test_result": bad, "fix_attempts": 0}) == "debug"
    assert (
        route_after_testing({"test_result": bad, "fix_attempts": 3, "max_attempts": 3})
        == "report"
    )
    assert route_after_testing({"error": "boom", "test_result": bad}) == "report"


def test_final_outcome():
    ok = {"total": 5, "failed": 0, "errors": 0}
    bad = {"total": 5, "failed": 2, "errors": 0}
    assert final_outcome({"test_result": ok, "review_passed": True})[0] == "completed"
    assert final_outcome({"error": "x"})[0] == "failed"
    assert final_outcome({"review_passed": False})[0] == "failed"
    assert final_outcome({"review_passed": True})[0] == "failed"  # never executed
    status, reason = final_outcome(
        {"review_passed": True, "test_result": bad, "fix_attempts": 2}
    )
    assert status == "failed" and "Unresolved" in reason


# ---------- full graph tests (fake agents) ----------
def test_happy_path():
    final = _run()
    assert final["status"] == "completed"
    assert final.get("fix_attempts", 0) == 0
    assert len(final["test_history"]) == 1


def test_review_failure_loops_back_to_code_generation():
    final = _run(sim={"review_fail_times": 1})
    assert final["review_rounds"] == 2
    assert final["code_generations"] == 2
    assert final["status"] == "completed"


def test_review_limit_stops_the_loop():
    final = _run(sim={"review_fail_times": 99}, max_attempts=2)
    assert final["status"] == "failed"
    assert final["review_rounds"] == 2
    assert "review" in final["report"].lower()


def test_failing_tests_trigger_debug_loop():
    final = _run(sim={"test_fail_times": 2})
    assert final["fix_attempts"] == 2
    assert [r["failed"] for r in final["test_history"]] == [2, 2, 0]
    assert final["status"] == "completed"


def test_attempt_limit_stops_and_reports_unresolved():
    final = _run(sim={"test_fail_times": 99}, max_attempts=2)
    assert final["status"] == "failed"
    assert final["fix_attempts"] == 2
    assert len(final["test_history"]) == 3
    assert "Unresolved" in final["report"]


def test_agent_exception_fails_safely():
    def boom(state):
        raise RuntimeError("LLM exploded")

    final = build_graph(nodes={"generate_code": boom}).invoke(
        _initial(), config={"recursion_limit": 60}
    )
    assert final["status"] == "failed"
    assert "LLM exploded" in final["error"]
    assert "FAILED" in final["report"]


# ---------- runner + database ----------
@pytest.fixture
def factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


def test_runner_logs_every_agent_and_completes_project(factory):
    final = run_workflow(
        "Demo", "Build a calculator", max_attempts=3, session_factory=factory
    )
    assert final["status"] == "completed"

    with factory() as session:
        project = session.get(Project, final["project_id"])
        assert project.status == ProjectStatus.COMPLETED
        assert project.finished_at is not None
        runs = session.scalars(
            select(AgentRun).where(AgentRun.project_id == project.id)
        ).all()
        assert len(runs) == 7  # analyze, plan, code, review, gen tests, run tests, report
        assert all(r.status == AgentStatus.SUCCESS for r in runs)


def test_runner_marks_project_failed_when_agent_crashes(factory):
    def boom(state):
        raise RuntimeError("kaboom")

    final = run_workflow(
        "Demo",
        "Build a calculator",
        max_attempts=3,
        nodes={"generate_code": boom},
        session_factory=factory,
    )
    assert final["status"] == "failed"

    with factory() as session:
        project = session.get(Project, final["project_id"])
        assert project.status == ProjectStatus.FAILED
        failed_runs = session.scalars(
            select(AgentRun).where(
                AgentRun.project_id == project.id,
                AgentRun.status == AgentStatus.FAILED,
            )
        ).all()
        assert [r.agent_name for r in failed_runs] == ["generate_code"]
        assert "kaboom" in failed_runs[0].error