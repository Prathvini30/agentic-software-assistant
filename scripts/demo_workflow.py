"""Run the workflow.

Fake agents only (free, no LLM calls):
    python -m scripts.demo_workflow --scenario fix

Real LLM agents for requirement analysis + planning (uses your API quota):
    python -m scripts.demo_workflow --real
    python -m scripts.demo_workflow --real --requirement "Write a function that checks if a year is a leap year"

Diagram:
    python -m scripts.demo_workflow --diagram
"""
import argparse
import sys
from pathlib import Path

from app.agents.registry import REAL_NODES
from app.database.db import init_db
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
        _print_section("Non-functional requirements", spec["non_functional_requirements"])
        _print_section("Missing or ambiguous", spec["missing_or_ambiguous"])
        _print_section("Assumptions", spec["assumptions"])
        _print_section("Expected behaviour", spec["expected_behaviour"])
        _print_section("Edge cases", spec["edge_cases"])

    plan = final.get("plan")
    if plan:
        print("\n=== Development plan (real LLM) ===")
        _print_section("Planned files", plan["planned_files"])
        print("Tasks:")
        for task in plan["tasks"]:
            print(f"  - [{task['assigned_agent']}] {task['title']}: {task['description']}")
        if plan["notes"]:
            print(f"Notes: {plan['notes']}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # LLM text may contain non-ASCII characters

    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", choices=SCENARIOS, default="happy")
    parser.add_argument("--real", action="store_true", help="use real LLM agents where available")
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

    init_db()
    final = run_workflow(
        name=f"Demo ({'real' if args.real else args.scenario})",
        requirement=args.requirement,
        sim=SCENARIOS[args.scenario],
        nodes=REAL_NODES if args.real else None,
    )

    print("--- Execution log ---")
    for line in final.get("log", []):
        print(line)

    if args.real:
        _print_analysis(final)

    print()
    print(final["report"])
    if final.get("error"):
        print(f"\nError detail: {final['error']}")
    print(f"\nProject id in database: {final['project_id']}")


if __name__ == "__main__":
    main()