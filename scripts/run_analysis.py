"""Run analysis code against a profiled dataset (needs explicit approval).

    python -m scripts.run_analysis 1 --approve
    python -m scripts.run_analysis 1 --approve --code-file my_analysis.py
    python -m scripts.run_analysis 1            (refused: no approval)
"""
import argparse
import base64
import sys
from pathlib import Path

from app.analysis.executor import AnalysisInputError, ApprovalRequired, run_analysis
from app.database.db import init_db

DEMO_CODE = '''
df = load_dataset().drop_duplicates()
df["region"] = df["region"].str.strip()
df["revenue"] = df["quantity"] * df["unit_price"] * (1 - df["discount"].fillna(0))

emit_value("total_rows_after_dedup", len(df))
emit_value("total_revenue", round(float(df["revenue"].sum()), 2))

by_region = df.groupby("region")["revenue"].sum().round(2).sort_values(ascending=False)
emit_table("revenue_by_region", by_region.reset_index())

by_region.plot(kind="bar", title="Revenue by region")
emit_chart("revenue_by_region_chart")
'''


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset_id", type=int)
    parser.add_argument("--approve", action="store_true", help="explicitly approve running the code")
    parser.add_argument("--code-file", help="analysis code to run (default: a demo analysis)")
    args = parser.parse_args()

    code = Path(args.code_file).read_text(encoding="utf-8") if args.code_file else DEMO_CODE
    init_db()
    try:
        outcome = run_analysis(args.dataset_id, code, approved=args.approve)
    except ApprovalRequired as exc:
        print(f"Approval required: {exc} (re-run with --approve)")
        return
    except AnalysisInputError as exc:
        print(f"Cannot run: {exc}")
        return

    print(f"Status: {outcome.status.upper()} ({outcome.duration_seconds}s)")
    for issue in outcome.issues:
        print(f"  - {issue}")
    if outcome.error:
        print(f"Error: {outcome.error}")
    run = outcome.run
    if not run:
        return
    for line in (run["error"] or {}).get("lines", []):
        print(f"  at {line}")

    if run["values"]:
        print("\nValues:")
        for item in run["values"]:
            print(f"  {item['label']} = {item['value']}")
    for table in run["tables"]:
        print(f"\nTable {table['label']} ({table['row_count']} rows): {table['columns']}")
        for row in table["rows"]:
            print(f"  {row}")
    if run["charts"]:
        folder = Path("reports")
        folder.mkdir(exist_ok=True)
        print("\nCharts:")
        for index, chart in enumerate(run["charts"]):
            path = folder / f"analysis_{args.dataset_id}_chart_{index}.png"
            path.write_bytes(base64.b64decode(chart["png_base64"]))
            print(f"  {chart['label']} -> {path}")
    if run["stdout"].strip():
        print("\nOutput printed by the code:")
        print(run["stdout"][:2000])


if __name__ == "__main__":
    main()