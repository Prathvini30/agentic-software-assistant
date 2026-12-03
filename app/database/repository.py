"""Small helper functions the agents, API and UI use to read/write the database.

Functions take a Session and flush (not commit). The caller's session_scope()
commits, so a multi-step operation is saved or rolled back as one unit.
"""
import hashlib
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.models import (
    AgentRun,
    AgentStatus,
    Approval,
    ApprovalDecision,
    ApprovalKind,
    DebugAttempt,
    FileKind,
    GeneratedFile,
    Project,
    ProjectStatus,
    Requirement,
    TestCaseRecord,
    TestCategory,
    TestRunResult,
)

TERMINAL_STATUSES = {
    ProjectStatus.COMPLETED,
    ProjectStatus.FAILED,
    ProjectStatus.REJECTED,
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------- projects ----------
def create_project(
    session: Session,
    name: str,
    language: str,
    requirement_text: str,
    user_id: int | None = None,
) -> Project:
    name = name.strip()
    requirement_text = requirement_text.strip()
    if not name:
        raise ValueError("Project name must not be empty.")
    if not requirement_text:
        raise ValueError("Requirement text must not be empty.")

    project = Project(
        name=name,
        language=language,
        user_id=user_id,
        status=ProjectStatus.CREATED,
    )
    project.requirements.append(Requirement(raw_text=requirement_text))
    session.add(project)
    session.flush()
    return project


def set_project_status(session: Session, project: Project, status: ProjectStatus) -> None:
    project.status = status
    project.updated_at = _now()
    if status in TERMINAL_STATUSES:
        project.finished_at = _now()
    session.flush()


# ---------- agent runs (execution log) ----------
def start_agent_run(
    session: Session,
    project_id: int,
    agent_name: str,
    input_data: dict | None = None,
    attempt_no: int = 0,
) -> AgentRun:
    run = AgentRun(
        project_id=project_id,
        agent_name=agent_name,
        status=AgentStatus.RUNNING,
        input_json=input_data,
        attempt_no=attempt_no,
    )
    session.add(run)
    session.flush()
    return run


def finish_agent_run(
    session: Session,
    run: AgentRun,
    output_data: dict | None = None,
    error: str | None = None,
) -> AgentRun:
    run.status = AgentStatus.FAILED if error else AgentStatus.SUCCESS
    run.output_json = output_data
    run.error = error
    run.ended_at = _now()
    session.flush()
    return run


# ---------- generated files ----------
def add_generated_file(
    session: Session,
    project_id: int,
    path: str,
    content: str,
    kind: FileKind = FileKind.SOURCE,
) -> GeneratedFile:
    """Store a file. Saving the same path again creates a new version."""
    latest = session.scalar(
        select(func.max(GeneratedFile.version)).where(
            GeneratedFile.project_id == project_id,
            GeneratedFile.path == path,
        )
    )
    data = content.encode("utf-8")
    record = GeneratedFile(
        project_id=project_id,
        path=path,
        kind=kind,
        content=content,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        version=(latest or 0) + 1,
    )
    session.add(record)
    session.flush()
    return record


# ---------- tests ----------
def add_test_case(
    session: Session,
    project_id: int,
    name: str,
    category: TestCategory,
    file_id: int | None = None,
) -> TestCaseRecord:
    record = TestCaseRecord(
        project_id=project_id, name=name, category=category, file_id=file_id
    )
    session.add(record)
    session.flush()
    return record


def record_test_result(
    session: Session,
    project_id: int,
    attempt_no: int,
    total: int,
    passed: int,
    failed: int,
    errors: int = 0,
    duration_seconds: float = 0.0,
    stdout: str = "",
    stderr: str = "",
    timed_out: bool = False,
) -> TestRunResult:
    if min(total, passed, failed, errors) < 0:
        raise ValueError("Test counts must not be negative.")
    if passed + failed + errors != total:
        raise ValueError("passed + failed + errors must equal total.")

    result = TestRunResult(
        project_id=project_id,
        attempt_no=attempt_no,
        total=total,
        passed=passed,
        failed=failed,
        errors=errors,
        duration_seconds=duration_seconds,
        stdout=stdout,
        stderr=stderr,
        timed_out=timed_out,
    )
    session.add(result)
    session.flush()
    return result


# ---------- debugging ----------
def add_debug_attempt(
    session: Session,
    project_id: int,
    attempt_no: int,
    root_cause: str,
    proposed_patch: str,
    applied: bool = False,
) -> DebugAttempt:
    record = DebugAttempt(
        project_id=project_id,
        attempt_no=attempt_no,
        root_cause=root_cause,
        proposed_patch=proposed_patch,
        applied=applied,
    )
    session.add(record)
    session.flush()
    return record


# ---------- approvals ----------
def request_approval(session: Session, project_id: int, kind: ApprovalKind) -> Approval:
    approval = Approval(project_id=project_id, kind=kind)
    session.add(approval)
    session.flush()
    return approval


def decide_approval(
    session: Session,
    approval: Approval,
    approved: bool,
    comment: str | None = None,
) -> Approval:
    if approval.decision != ApprovalDecision.PENDING:
        raise ValueError("This approval has already been decided.")
    approval.decision = (
        ApprovalDecision.APPROVED if approved else ApprovalDecision.REJECTED
    )
    approval.comment = comment
    approval.decided_at = _now()
    session.flush()
    return approval


# ---------- dashboard ----------
def get_dashboard_stats(session: Session, recent_limit: int = 10) -> dict:
    total = session.scalar(select(func.count(Project.id))) or 0
    completed = (
        session.scalar(
            select(func.count(Project.id)).where(
                Project.status == ProjectStatus.COMPLETED
            )
        )
        or 0
    )
    failed = (
        session.scalar(
            select(func.count(Project.id)).where(Project.status == ProjectStatus.FAILED)
        )
        or 0
    )
    tests_executed = session.scalar(
        select(func.coalesce(func.sum(TestRunResult.total), 0))
    )

    recent = session.scalars(
        select(AgentRun)
        .order_by(AgentRun.started_at.desc(), AgentRun.id.desc())
        .limit(recent_limit)
    ).all()

    return {
        "total_projects": total,
        "successful_workflows": completed,
        "failed_workflows": failed,
        "total_tests_executed": int(tests_executed or 0),
        "recent_activity": [
            {
                "project_id": r.project_id,
                "agent": r.agent_name,
                "status": r.status.value,
                "started_at": r.started_at.isoformat(),
            }
            for r in recent
        ],
    }