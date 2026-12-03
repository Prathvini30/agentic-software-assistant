"""Routing decisions. Pure functions (no LLM, no database) so they are easy to test.

Each function receives the state and returns the NAME of the next node.
"""


def all_tests_passed(state: dict) -> bool:
    """True only if tests really ran (total > 0) and nothing failed."""
    result = state.get("test_result")
    if not result:
        return False
    return (
        result.get("total", 0) > 0
        and result.get("failed", 0) == 0
        and result.get("errors", 0) == 0
    )


def guard(next_node: str):
    """For simple steps: continue normally, but jump to the report on any error."""

    def _route(state: dict) -> str:
        return "report" if state.get("error") else next_node

    return _route


def route_after_review(state: dict) -> str:
    if state.get("error"):
        return "report"
    if state.get("review_passed"):
        # After a fix, tests already exist, so skip test generation.
        return "run_tests" if state.get("test_files") else "generate_tests"
    if state.get("review_rounds", 0) >= state.get("max_attempts", 3):
        return "report"  # give up and report unresolved review issues
    return "generate_code"  # send feedback back to the Code Generation Agent


def route_after_testing(state: dict) -> str:
    if state.get("error"):
        return "report"
    if all_tests_passed(state):
        return "report"
    if state.get("fix_attempts", 0) >= state.get("max_attempts", 3):
        return "report"  # attempts exhausted: stop and report unresolved
    return "debug"


def final_outcome(state: dict) -> tuple[str, str]:
    """Return (status, reason). The ONLY place a final status is decided."""
    limit = state.get("max_attempts", 3)
    if state.get("error"):
        return "failed", f"Workflow error: {state['error']}"
    if all_tests_passed(state):
        return "completed", "All tests passed."
    if not state.get("review_passed"):
        return "failed", f"Code review did not pass within {limit} round(s)."
    result = state.get("test_result")
    if not result:
        return "failed", "Tests were never executed."
    return "failed", (
        f"Unresolved: {result.get('failed', 0) + result.get('errors', 0)} test(s) "
        f"still failing after {state.get('fix_attempts', 0)} fix attempt(s)."
    )