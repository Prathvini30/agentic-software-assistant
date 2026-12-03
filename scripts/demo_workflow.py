"""Run the skeleton workflow with fake agents.

    python -m scripts.demo_workflow --scenario fix
    python -m scripts.demo_workflow --diagram
"""
import argparse
from pathlib import Path

from app.database.db import init_db
from app.workflow.graph import build_graph
from app.workflow.runner import run_workflow

SCENARIOS = {
    "happy": {},  # everything passes first time
    "review": {"review_fail_times": 1},  # first review fails
    "fix": {"test_fail_times": 2},  # tests fail twice, then pass
    "exhaust": {"test_fail_times": 99},  # tests never pass: hits the limit
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", choices=SCENARIOS, default="happy")
    parser.add_argument(
        "--diagram", action="store_true", help="print and save a Mermaid diagram"
    )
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
        name=f"Demo ({args.scenario})",
        requirement="Create a function that validates PAN card numbers.",
        sim=SCENARIOS[args.scenario],
    )

    print("--- Execution log ---")
    for line in final.get("log", []):
        print(line)
    print()
    print(final["report"])
    print()
    print(f"Project id in database: {final['project_id']}")


if __name__ == "__main__":
    main()