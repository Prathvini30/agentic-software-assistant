import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.database import repository as repo
from app.database.db import init_db, make_engine
from app.database.models import (
    AgentStatus,
    ApprovalDecision,
    ApprovalKind,
    FileKind,
    Project,
    ProjectStatus,
    Requirement,
)


@pytest.fixture
def engine():
    eng = make_engine("sqlite:///:memory:")
    init_db(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine):
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as s:
        yield s


def _project(session, name="Demo"):
    return repo.create_project(session, name, "python", "Build a calculator")


def test_init_db_creates_all_tables(engine):
    expected = {
        "users",
        "projects",
        "requirements",
        "agent_runs",
        "generated_files",
        "test_cases",
        "test_results",
        "debug_attempts",
        "approvals",
        "datasets",
    }
    assert set(inspect(engine).get_table_names()) == expected


def test_create_project_creates_requirement(session):
    project = _project(session)
    assert project.id is not None
    assert project.status == ProjectStatus.CREATED
    assert len(project.requirements) == 1
    assert project.requirements[0].raw_text == "Build a calculator"


def test_create_project_rejects_empty_input(session):
    with pytest.raises(ValueError):
        repo.create_project(session, "   ", "python", "text")
    with pytest.raises(ValueError):
        repo.create_project(session, "name", "python", "   ")


def test_agent_run_lifecycle(session):
    project = _project(session)
    run = repo.start_agent_run(session, project.id, "requirement_agent", {"x": 1})
    assert run.status == AgentStatus.RUNNING
    assert run.ended_at is None

    repo.finish_agent_run(session, run, output_data={"ok": True})
    assert run.status == AgentStatus.SUCCESS
    assert run.ended_at is not None

    bad = repo.start_agent_run(session, project.id, "code_agent")
    repo.finish_agent_run(session, bad, error="boom")
    assert bad.status == AgentStatus.FAILED
    assert bad.error == "boom"


def test_file_versions_increment_and_hash(session):
    project = _project(session)
    v1 = repo.add_generated_file(session, project.id, "calc.py", "print(1)")
    v2 = repo.add_generated_file(session, project.id, "calc.py", "print(2)")
    other = repo.add_generated_file(
        session, project.id, "test_calc.py", "assert True", kind=FileKind.TEST
    )
    assert (v1.version, v2.version, other.version) == (1, 2, 1)
    assert v1.sha256 != v2.sha256
    assert len(v1.sha256) == 64
    assert v1.size_bytes == len("print(1)".encode())


def test_test_result_validation(session):
    project = _project(session)
    ok = repo.record_test_result(
        session, project.id, attempt_no=0, total=5, passed=3, failed=1, errors=1
    )
    assert ok.total == 5
    with pytest.raises(ValueError):
        repo.record_test_result(
            session, project.id, attempt_no=0, total=5, passed=5, failed=1
        )
    with pytest.raises(ValueError):
        repo.record_test_result(
            session, project.id, attempt_no=0, total=-1, passed=-1, failed=0
        )


def test_foreign_keys_enforced(session):
    session.add(Requirement(project_id=999, raw_text="orphan"))
    with pytest.raises(IntegrityError):
        session.flush()


def test_cascade_delete(session):
    project = _project(session)
    repo.start_agent_run(session, project.id, "a")
    repo.add_generated_file(session, project.id, "x.py", "pass")
    repo.record_test_result(session, project.id, 0, total=1, passed=1, failed=0)
    session.flush()

    session.delete(project)
    session.flush()

    assert session.scalar(select(func.count(Requirement.id))) == 0
    assert session.scalar(select(func.count(Project.id))) == 0


def test_approval_flow(session):
    project = _project(session)
    approval = repo.request_approval(session, project.id, ApprovalKind.CODE_EXECUTION)
    assert approval.decision == ApprovalDecision.PENDING
    assert approval.decided_at is None

    repo.decide_approval(session, approval, approved=True, comment="looks safe")
    assert approval.decision == ApprovalDecision.APPROVED
    assert approval.decided_at is not None

    with pytest.raises(ValueError):
        repo.decide_approval(session, approval, approved=False)


def test_dashboard_stats(session):
    p1 = _project(session, "A")
    p2 = _project(session, "B")
    p3 = _project(session, "C")
    repo.set_project_status(session, p1, ProjectStatus.COMPLETED)
    repo.set_project_status(session, p2, ProjectStatus.FAILED)
    repo.set_project_status(session, p3, ProjectStatus.RUNNING)
    repo.record_test_result(session, p1.id, 0, total=5, passed=5, failed=0)
    repo.start_agent_run(session, p1.id, "report_agent")

    stats = repo.get_dashboard_stats(session)
    assert stats["total_projects"] == 3
    assert stats["successful_workflows"] == 1
    assert stats["failed_workflows"] == 1
    assert stats["total_tests_executed"] == 5
    assert stats["recent_activity"][0]["agent"] == "report_agent"
    assert p1.finished_at is not None
    assert p3.finished_at is None