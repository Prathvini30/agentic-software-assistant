"""Upload and profile a dataset file.

    python -m scripts.profile_dataset data\\samples\\sales_sample.csv
    python -m scripts.profile_dataset mydata.xlsx --json
"""
import argparse
import json
import sys
from pathlib import Path

from app.analysis.service import ingest_dataset
from app.analysis.upload import UploadRejected
from app.database.db import init_db
from app.utils.config import get_settings


def _highlight(column: dict) -> str:
    kind = column["kind"]
    if kind in ("integer", "float") and "min" in column:
        return f"min {column['min']:.6g} | max {column['max']:.6g} | mean {column['mean']:.6g}"
    if kind == "datetime" and "min" in column:
        return f"{column['min'][:10]} to {column['max'][:10]}"
    if kind == "text" and column.get("top_values"):
        top = column["top_values"][0]
        return f"top: {top['value']!r} ({top['count']})"
    if kind == "boolean":
        return f"true {column['true_count']} | false {column['false_count']}"
    return ""


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("path")
    parser.add_argument("--json", action="store_true", help="print the full profile as JSON")
    args = parser.parse_args()

    path = Path(args.path)
    if not path.is_file():
        print(f"File not found: {path}")
        return
    limit = get_settings().max_upload_bytes
    if path.stat().st_size > limit:
        print(f"File is larger than the {limit // (1024 * 1024)} MB limit; not read.")
        return

    init_db()
    try:
        result = ingest_dataset(path.name, path.read_bytes())
    except UploadRejected as exc:
        print(f"Upload rejected: {exc}")
        return

    print(f"Dataset id {result.dataset_id}: {result.status.upper()}")
    if result.error:
        print(f"Reason: {result.error}")
    profile = result.profile
    if not profile:
        return

    if args.json:
        print(json.dumps(profile, indent=2, ensure_ascii=False))
        return

    print(
        f"{profile['row_count']} rows x {profile['column_count']} columns | "
        f"duplicate rows: {profile['duplicate_rows']} | format: {profile['format']}"
    )
    for note in profile["warnings"]:
        print(f"WARNING: {note}")
    print(f"\n{'#':>2}  {'column':<18}{'kind':<10}{'missing':>8}{'unique':>8}  details")
    for column in profile["columns"]:
        print(
            f"{column['position']:>2}  {column['name'][:17]:<18}{column['kind']:<10}"
            f"{column['missing_pct']:>7.1f}%{column['unique']:>8}  {_highlight(column)}"
        )


if __name__ == "__main__":
    main()