"""Placeholder agents that simulate behaviour without calling any LLM.

The state key "sim" controls them:
    review_fail_times: how many reviews fail before one passes
    test_fail_times:   how many fix attempts are needed before tests pass
Real agents will replace these one at a time in later phases.
All text is plain ASCII so it prints safely in the Windows console.
"""
from app.workflow.routing import final_outcome


def analyze_requirements(state: dict) -> dict:
    text = state["requirement_text"]
    spec = {
        "functional": [f"The system shall: {text[:80]}"],
        "non_functional": ["Clear error handling", "Readable, documented code"],
        "ambiguities": [],
    }
    return {
        "spec": spec,
        "log": ["[requirement_agent] analysed the requirement (simulated)"],
    }


def plan_project(state: dict) -> dict:
    tasks = ["Implement core module", "Add input validation", "Write tests"]
    return {
        "tasks": tasks,
        "log": [f"[project_manager] created {len(tasks)} tasks (simulated)"],
    }


def generate_code(state: dict) -> dict:
    version = state.get("code_generations", 0) + 1
    note = ""
    if state.get("review_issues"):
        note = f" addressing {len(state['review_issues'])} review issue(s)"
    return {
        "files": {"main.py": f"# simulated code, version {version}\n"},
        "code_generations": version,
        "log": [f"[code_agent] generated code v{version}{note} (simulated)"],
    }


def review_code(state: dict) -> dict:
    rounds = state.get("review_rounds", 0) + 1
    fail_times = state.get("sim", {}).get("review_fail_times", 0)
    passed = rounds > fail_times
    issues = [] if passed else ["Simulated issue: missing input validation"]
    verdict = "PASSED" if passed else "FAILED"
    return {
        "review_passed": passed,
        "review_issues": issues,
        "review_rounds": rounds,
        "log": [f"[review_agent] review round {rounds}: {verdict} (simulated)"],
    }


def generate_tests(state: dict) -> dict:
    cases = [
        {"name": "test_valid_input", "category": "positive"},
        {"name": "test_empty_input", "category": "negative"},
        {"name": "test_max_length", "category": "boundary"},
    ]
    return {
        "test_files": {"test_main.py": "# simulated pytest file\n"},
        "test_cases": cases,
        "log": [f"[test_generation_agent] created {len(cases)} test cases (simulated)"],
    }


def run_tests(state: dict) -> dict:
    fixes_so_far = state.get("fix_attempts", 0)
    fail_times = state.get("sim", {}).get("test_fail_times", 0)
    failing = fixes_so_far < fail_times
    result = {
        "total": 5,
        "passed": 3 if failing else 5,
        "failed": 2 if failing else 0,
        "errors": 0,
        "duration_seconds": 0.0,
        "simulated": True,
    }
    return {
        "test_result": result,
        "test_history": [result],
        "log": [
            f"[testing_agent] {result['passed']}/{result['total']} passed "
            "(SIMULATED, nothing was executed)"
        ],
    }


def debug(state: dict) -> dict:
    attempt = state.get("fix_attempts", 0) + 1
    files = dict(state.get("files", {}))
    files["main.py"] = files.get("main.py", "") + f"# simulated fix {attempt}\n"
    return {
        "fix_attempts": attempt,
        "files": files,
        "log": [f"[debugging_agent] fix attempt {attempt} applied (simulated)"],
    }


def report(state: dict) -> dict:
    status, reason = final_outcome(state)
    result = state.get("test_result") or {}
    simulated = bool(result.get("simulated"))
    lines = [
        f"REPORT: {state.get('project_name', 'unnamed project')}",
        f"Final status: {status.upper()}",
        f"Reason: {reason}",
        f"Review rounds: {state.get('review_rounds', 0)}",
        f"Fix attempts: {state.get('fix_attempts', 0)} (limit {state.get('max_attempts', 3)})",
        f"Test runs: {len(state.get('test_history', []))}",
    ]
    if result:
        lines.append(
            f"Latest tests: {result.get('passed', 0)}/{result.get('total', 0)} passed"
        )
    if simulated:
        lines.append("NOTE: results come from simulated agents; no code was executed.")
    return {
        "report": "\n".join(lines),
        "status": status,
        "log": [f"[report_agent] final status: {status}"],
    }


FAKE_NODES = {
    "analyze_requirements": analyze_requirements,
    "plan_project": plan_project,
    "generate_code": generate_code,
    "review_code": review_code,
    "generate_tests": generate_tests,
    "run_tests": run_tests,
    "debug": debug,
    "report": report,
}