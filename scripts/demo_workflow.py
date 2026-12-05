"""Run the workflow.

Fake agents only (free, no LLM calls, nothing executed):
    python -m scripts.demo_workflow --scenario fix

Real agents up to test generation (LLM calls, nothing executed):
    python -m scripts.demo_workflow --real

Real agents INCLUDING running the generated tests in the Docker sandbox:
    python -m scripts.demo_workflow --real --approve-execution
    python -m scripts.demo_workflow --real --approve-execution --show-code --show-tests

Diagram:
    python -m scripts.demo_workflow --diagram
"""
import argparse
import sys
from pathlib import Path

from app.agents.registry import REAL_NODES
from app.database.db import init_db
from app.sandbox.docker_runner import check_sandbox
from app.workflow.graph import build_graph
from app.workflow.runner import run_workflow

DEFAULT_REQUIREMENT = "Create a function that validates Indian PAN card numbers."

SCENARIOS = {
    "happy": {},  # everything passes first time
    "review": {"review_fail_times": 1},  # first review fails
    "fix": {"test_fail_times": 2},  # tests fail twice, then pass
    "exhaust": {"test_fail_times": 99},  # tests never pass: hits the limit
}


def _print_section(title: str, items: list[str]) -> None:
    print(f"{title}:")
    if not items:
        print("  (none)")
    for item in items:
        print(f"  - {item}")


def _print_analysis(final: dict) -> None:
    spec = final.get("spec")
    if spec:
        print("\n=== Requirement analysis (real LLM) ===")
        print(f"Title:   {spec['project_title']}")
        print(f"Summary: {spec['summary']}")
        _print_section("Functional requirements", spec["functional_requirements"])
        _print_section("Missing or ambiguous", spec["missing_or_ambiguous"])
        _print_section("Edge cases", spec["edge_cases"])

    plan = final.get("plan")
    if plan:
        print("\n=== Development plan (real LLM) ===")
        _print_section("Planned files", plan["planned_files"])


def _print_code(final: dict, show_code: bool) -> None:
    if not final.get("workspace_path"):
        return
    files = final.get("files") or {}
    print("\n=== Generated code (real LLM) ===")
    print(f"Saved in: {final['workspace_path']}")
    for path, content in files.items():
        print(f"  - {path} ({len(content.encode('utf-8'))} bytes)")
    if show_code:
        for path, content in files.items():
            print(f"\n----- {path} -----\n{content}")

    print("\n=== Code review ===")
    print(f"Rounds: {final.get('review_rounds', 0)}   Passed: {final.get('review_passed')}")
    if final.get("review_summary"):
        print(f"Summary: {final['review_summary']}")
    _print_section("Issues from the latest review", final.get("review_issues", []))


def _print_tests(final: dict, show_tests: bool) -> None:
    if not final.get("tests_written"):
        return
    print("\n=== Generated tests (real LLM) ===")
    for path, content in (final.get("test_files") or {}).items():
        print(f"  - {path} ({len(content.encode('utf-8'))} bytes)")
    for category in ("positive", "negative", "boundary"):
        cases = [c for c in final.get("test_cases", []) if c["category"] == category]
        print(f"{category.capitalize()} ({len(cases)}):")
        for case in cases:
            print(f"  - {case['name']}: {case['description']}")
    if show_tests:
        for path, content in (final.get("test_files") or {}).items():
            print(f"\n----- {path} -----\n{content}")


def _print_sandbox_result(final: dict) -> None:
    result = final.get("test_result")
    if not result or result.get("simulated", True):
        return
    print("\n=== Sandbox test run (REAL execution in Docker) ===")
    print(
        f"Total {result['total']} | passed {result['passed']} | failed {result['failed']} "
        f"| errors {result['errors']} | {result['duration_seconds']}s "
        f"| timed out: {result['timed_out']}"
    )
    print(f"Runs so far: {len(final.get('test_history', []))}")
    for note in result.get("notes", []):
        print(f"Note: {note}")
    for failure in result.get("failures", []):
        message = failure["message"].strip()
        last_line = message.splitlines()[-1] if message else ""
        print(f"  - [{failure['outcome']}] {failure['test']}: {last_line}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # LLM text may contain non-ASCII characters

    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", choices=SCENARIOS, default="happy")
    parser.add_argument("--real", action="store_true", help="use real agents where available")
    parser.add_argument(
        "--approve-execution",
        action="store_true",
        help="allow generated tests to run in the Docker sandbox",
    )
    parser.add_argument("--show-code", action="store_true", help="print the generated code")
    parser.add_argument("--show-tests", action="store_true", help="print the generated tests")
    parser.add_argument("--requirement", default=DEFAULT_REQUIREMENT)
    parser.add_argument("--diagram", action="store_true", help="print and save a Mermaid diagram")
    args = parser.parse_args()

    if args.diagram:
        mermaid = build_graph().get_graph().draw_mermaid()
        path = Path("docs") / "workflow.mmd"
        path.write_text(mermaid, encoding="utf-8")
        print(mermaid)
        print(f"\nSaved to {path}")
        return

    if args.real and args.approve_execution:
        ok, message = check_sandbox()
        if not ok:
            print(f"Sandbox not ready, stopping before any LLM call: {message}")
            return
    if args.real and not args.approve_execution:
        print(
            "NOTE: without --approve-execution the workflow will stop at the test step "
            "(nothing is executed)."
        )

    init_db()
    final = run_workflow(
        name=f"Demo ({'real' if args.real else args.scenario})",
        requirement=args.requirement,
        sim=SCENARIOS[args.scenario],
        nodes=REAL_NODES if args.real else None,
        execution_approved=args.approve_execution,
    )

    print("--- Execution log ---")
    for line in final.get("log", []):
        print(line)

    if args.real:
        _print_analysis(final)
        _print_code(final, args.show_code)
        _print_tests(final, args.show_tests)
        _print_sandbox_result(final)

    print()
    print(final["report"])
    if final.get("error"):
        print(f"\nError detail: {final['error']}")
    print(f"\nProject id in database: {final['project_id']}")


if __name__ == "__main__":
    main()