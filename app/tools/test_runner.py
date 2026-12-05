"""Turns a raw sandbox run into the test_result dictionary the workflow uses.

Rules (conservative on purpose): only a clean run counts as passing. A timeout,
crash, collection error, skipped test, or a declared test that never ran is an ERROR.
"""
from app.sandbox.docker_runner import SandboxLimits, SandboxRun, run_in_sandbox

MAX_TEXT = 20_000
MAX_FAILURES = 20
MAX_MESSAGE = 600


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "\n[...]"


def build_test_result(run: SandboxRun, expected_min: int = 0) -> dict:
    passed = failed = errors = 0
    failures: list[dict] = []
    notes: list[str] = []

    def add_failure(test: str, outcome: str, message: str) -> None:
        if len(failures) < MAX_FAILURES:
            failures.append(
                {"test": test, "outcome": outcome, "message": _clip(message, MAX_MESSAGE)}
            )

    if run.timed_out:
        errors = 1
        notes.append(
            "The test run exceeded the sandbox time limit and was stopped "
            "(possible infinite loop)."
        )
        add_failure("(sandbox)", "error", notes[-1])
    elif run.summary is None:
        errors = 1
        notes.append(
            f"The test run produced no readable results (exit code {run.exit_code}); "
            "it may have crashed or run out of memory."
        )
        add_failure("(sandbox)", "error", notes[-1])
    else:
        summary = run.summary
        counts = summary["counts"]
        passed = counts["passed"]
        failed = counts["failed"]
        errors = counts["error"] + counts["skipped"]  # skipped tests do not count as passing

        for item in summary.get("results", []):
            if isinstance(item, list) and len(item) == 3 and item[1] != "passed":
                nodeid, outcome, message = item
                label = "failed" if outcome == "failed" else "error"
                if outcome == "skipped":
                    message = "Skipped tests are not accepted as passing. " + str(message)
                add_failure(str(nodeid), label, str(message))

        executed = passed + failed + errors
        collect_errors = [
            item
            for item in summary.get("collect_errors", [])
            if isinstance(item, list) and len(item) == 2
        ]
        for nodeid, message in collect_errors:
            errors += 1
            add_failure(str(nodeid), "error", "Collection error: " + str(message))

        if executed + len(collect_errors) == 0:
            errors = 1
            notes.append("No tests were collected.")
            add_failure("(sandbox)", "error", notes[-1])
        elif not collect_errors and executed < expected_min:
            missing = expected_min - executed
            errors += missing
            notes.append(f"{missing} declared test(s) did not run.")
            add_failure("(sandbox)", "error", notes[-1])

        if run.exit_code != 0 and failed + errors == 0:
            errors += 1
            notes.append(
                f"pytest exited with code {run.exit_code} although no test failed; "
                "treating the run as not passed."
            )
            add_failure("(sandbox)", "error", notes[-1])

    return {
        "total": passed + failed + errors,
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "duration_seconds": round(run.duration_seconds, 3),
        "timed_out": run.timed_out,
        "exit_code": run.exit_code,
        "simulated": False,
        "failures": failures,
        "notes": notes,
        "stdout": _clip(run.stdout, MAX_TEXT),
        "stderr": _clip(run.stderr, MAX_TEXT),
    }


def run_project_tests(
    project_folder, expected_min: int = 0, limits: SandboxLimits | None = None
) -> dict:
    run = run_in_sandbox(project_folder, limits=limits)
    return build_test_result(run, expected_min)