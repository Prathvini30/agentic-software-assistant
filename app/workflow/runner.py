"""Runs one workflow for one project and keeps the database in sync."""
from app.database import repository as repo
from app.database.db import get_sessionmaker, session_scope
from app.database.models import (
    ApprovalKind,
    FileKind,
    Project,
    ProjectStatus,
    TestCategory,
)
from app.utils.config import get_settings
from app.workflow.graph import build_graph


def run_workflow(
    name: str,
    requirement: str,
    language: str = "python",
    sim: dict | None = None,
    max_attempts: int | None = None,
    nodes: dict | None = None,
    session_factory=None,
    execution_approved: bool = False,
) -> dict:
    factory = session_factory or get_sessionmaker()
    limit = max_attempts if max_attempts is not None else get_settings().max_fix_attempts

    with session_scope(factory) as session:
        project = repo.create_project(session, name, language, requirement)
        repo.set_project_status(session, project, ProjectStatus.RUNNING)
        project_id = project.id

        # If a real test runner is used, the approval decision is recorded.
        if nodes and "run_tests" in nodes:
            approval = repo.request_approval(
                session, project_id, ApprovalKind.CODE_EXECUTION
            )
            repo.decide_approval(
                session,
                approval,
                approved=execution_approved,
                comment="Decision supplied by the caller of run_workflow",
            )

    initial = {
        "project_id": project_id,
        "project_name": name,
        "requirement_text": requirement,
        "language": language,
        "max_attempts": limit,
        "sim": sim or {},
        "execution_approved": execution_approved,
    }

    graph = build_graph(nodes=nodes, session_factory=factory)
    try:
        final = graph.invoke(initial, config={"recursion_limit": 60})
    except Exception as exc:  # noqa: BLE001 - never leave a project stuck as "running"
        final = {
            **initial,
            "status": "failed",
            "error": f"workflow crashed: {exc}",
            "log": [f"[workflow] crashed: {exc}"],
            "report": f"REPORT: {name}\nFinal status: FAILED\nReason: workflow crashed: {exc}",
        }

    final_status = (
        ProjectStatus.COMPLETED
        if final.get("status") == "completed"
        else ProjectStatus.FAILED
    )
    with session_scope(factory) as session:
        project = session.get(Project, project_id)
        if final.get("spec") and project.requirements:
            project.requirements[0].structured_json = final["spec"]

        # Only store files that a real agent actually wrote to disk.
        if final.get("workspace_path"):
            for path, content in (final.get("files") or {}).items():
                repo.add_generated_file(
                    session, project_id, path, content, FileKind.SOURCE
                )

        if final.get("tests_written"):
            file_ids: dict[str, int] = {}
            for path, content in (final.get("test_files") or {}).items():
                record = repo.add_generated_file(
                    session, project_id, path, content, FileKind.TEST
                )
                file_ids[path] = record.id
            for case in final.get("test_cases") or []:
                repo.add_test_case(
                    session,
                    project_id,
                    case["name"],
                    TestCategory(case["category"]),
                    file_id=file_ids.get(case.get("file", "")),
                )

        # Only REAL sandbox runs are stored; simulated numbers never are.
        for index, result in enumerate(final.get("test_history") or []):
            if result.get("simulated"):
                continue
            repo.record_test_result(
                session,
                project_id,
                attempt_no=index,
                total=result["total"],
                passed=result["passed"],
                failed=result["failed"],
                errors=result.get("errors", 0),
                duration_seconds=result.get("duration_seconds", 0.0),
                stdout=result.get("stdout", ""),
                stderr=result.get("stderr", ""),
                timed_out=result.get("timed_out", False),
            )

        repo.set_project_status(session, project, final_status)

    return final