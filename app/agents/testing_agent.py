"""Testing Agent: runs the generated tests in the Docker sandbox.

It runs only with explicit approval, and it fails safely if the sandbox is not
available. It never reports results it did not actually obtain.
"""
from app.agents.base import AgentError
from app.sandbox.docker_runner import SandboxError, check_sandbox
from app.tools.file_manager import project_dir
from app.tools.test_runner import run_project_tests


def run_tests(state: dict) -> dict:
    if not state.get("tests_written") or not state.get("workspace_path"):
        raise AgentError("There are no real test files on disk to run.")
    if not state.get("execution_approved"):
        raise AgentError("Sandbox execution was not approved. Nothing was run.")

    ok, message = check_sandbox()
    if not ok:
        raise AgentError(f"Sandbox unavailable: {message}")

    folder = project_dir(state["project_id"])
    expected = len(state.get("test_cases") or [])
    try:
        result = run_project_tests(folder, expected_min=expected)
    except SandboxError as exc:
        raise AgentError(f"Sandbox error: {exc}") from exc

    return {
        "test_result": result,
        "test_history": [result],
        "log": [
            f"[testing_agent] SANDBOX run: {result['passed']}/{result['total']} passed, "
            f"{result['failed']} failed, {result['errors']} error(s) "
            f"in {result['duration_seconds']}s"
        ],
    }