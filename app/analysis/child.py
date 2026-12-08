"""Runs the analysis code. Started by harness.py as a SEPARATE process, so it never holds
the result-line nonce and its stdout never reaches the host directly."""
import builtins
import json
import math
import os
import re
import sys
import traceback

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import policy  # noqa: E402
from profiler import ProfileLimits, load_frame  # noqa: E402

OUT = os.environ["OUT_DIR"]
FORMAT = os.environ["DATASET_FORMAT"]
LABEL = re.compile(r"[A-Za-z][A-Za-z0-9_ .\-]{0,99}")

VALUES: list[dict] = []
TABLES: list[dict] = []
CHART_LABELS: list[str] = []
USED: set[str] = set()


class Bounded:
    """A write-only stream that keeps at most `limit` characters."""

    encoding = "utf-8"

    def __init__(self, limit: int):
        self.limit = limit
        self.parts: list[str] = []
        self.size = 0
        self.truncated = False

    def write(self, text):
        text = str(text)
        room = self.limit - self.size
        if room > 0:
            piece = text[:room]
            self.parts.append(piece)
            self.size += len(piece)
        if len(text) > max(room, 0):
            self.truncated = True
        return len(text)

    def flush(self):
        pass

    def isatty(self):
        return False

    def writable(self):
        return True

    def value(self) -> str:
        return "".join(self.parts)


STDOUT = Bounded(policy.MAX_STREAM_CHARS)
STDERR = Bounded(policy.MAX_STREAM_CHARS)


# ---------- the API available to analysis code ----------
def _check_label(label) -> None:
    if not isinstance(label, str) or not LABEL.fullmatch(label):
        raise ValueError(
            "labels must start with a letter and use only letters, digits, spaces, "
            "'_', '.', '-' (max 100 characters)"
        )
    if label in USED:
        raise ValueError(f"label {label!r} was already used")


def _cell(value):
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    return str(value)[:200]


def load_dataset():
    """Return the dataset as a DataFrame, parsed exactly as it was profiled."""
    limits = ProfileLimits(
        max_rows=int(os.environ["MAX_ROWS"]),
        max_columns=int(os.environ["MAX_COLS"]),
        max_xlsx_uncompressed_bytes=int(os.environ["MAX_XLSX_BYTES"]),
    )
    return load_frame(f"/data/data.{FORMAT}", FORMAT, limits)


def emit_value(label, value):
    """Report ONE number, text or boolean that your code computed."""
    if isinstance(value, np.generic):
        value = value.item()
    if value is None or isinstance(value, (bool, int)):
        pass
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("the value is NaN or infinite (check for missing data)")
    elif isinstance(value, str):
        if len(value) > policy.MAX_STRING_CHARS:
            raise ValueError(f"text values are limited to {policy.MAX_STRING_CHARS} characters")
    else:
        raise ValueError(
            f"unsupported value type {type(value).__name__}; use emit_table for tables"
        )
    _check_label(label)
    if len(VALUES) >= policy.MAX_VALUES:
        raise ValueError(f"at most {policy.MAX_VALUES} values may be reported")
    USED.add(label)
    VALUES.append({"label": label, "value": value})


def emit_table(label, data):
    """Report a small table (a DataFrame or Series, at most 50 rows)."""
    if isinstance(data, pd.Series):
        frame = data.to_frame()
    elif isinstance(data, pd.DataFrame):
        frame = data
    else:
        raise ValueError("emit_table needs a DataFrame or a Series")
    if not isinstance(frame.index, pd.RangeIndex):
        frame = frame.reset_index()
    if frame.shape[1] == 0:
        raise ValueError("the table has no columns")
    if len(frame) > policy.MAX_TABLE_ROWS:
        raise ValueError(
            f"tables are limited to {policy.MAX_TABLE_ROWS} rows; aggregate the data or use head()"
        )
    if frame.shape[1] > policy.MAX_TABLE_COLS:
        raise ValueError(f"tables are limited to {policy.MAX_TABLE_COLS} columns")
    _check_label(label)
    if len(TABLES) >= policy.MAX_TABLES:
        raise ValueError(f"at most {policy.MAX_TABLES} tables may be reported")
    rows = [[_cell(v) for v in row] for row in frame.itertuples(index=False, name=None)]
    USED.add(label)
    TABLES.append(
        {
            "label": label,
            "columns": [str(c)[:100] for c in frame.columns],
            "rows": rows,
            "row_count": len(rows),
        }
    )


def emit_chart(label):
    """Save the current matplotlib figure as a chart."""
    _check_label(label)
    if len(CHART_LABELS) >= policy.MAX_CHARTS:
        raise ValueError(f"at most {policy.MAX_CHARTS} charts may be reported")
    if not plt.get_fignums():
        raise ValueError("there is no figure to save; create a plot first")
    figure = plt.gcf()
    path = os.path.join(OUT, f"chart_{len(CHART_LABELS)}.png")
    figure.savefig(path, format="png", dpi=100, bbox_inches="tight")
    plt.close(figure)
    if os.path.getsize(path) > policy.MAX_CHART_BYTES:
        os.remove(path)
        raise ValueError("the chart image is too large; simplify the plot")
    USED.add(label)
    CHART_LABELS.append(label)


# ---------- running the code ----------
REAL_IMPORT = builtins.__import__


def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level != 0 or name.split(".")[0] not in policy.ALLOWED_IMPORTS:
        raise ImportError(f"import of '{name}' is not allowed in analysis code")
    return REAL_IMPORT(name, globals, locals, fromlist, level)


def build_namespace() -> dict:
    safe = {k: v for k, v in vars(builtins).items() if k not in policy.BLOCKED_BUILTINS}
    safe["__import__"] = guarded_import
    return {
        "__builtins__": safe,
        "__name__": "__main__",
        "pd": pd,
        "np": np,
        "plt": plt,
        "load_dataset": load_dataset,
        "emit_value": emit_value,
        "emit_table": emit_table,
        "emit_chart": emit_chart,
    }


def describe_error(exc: BaseException, code_lines: list[str]) -> dict:
    lines = []
    for frame in traceback.extract_tb(exc.__traceback__):
        if frame.filename == "analysis.py" and frame.lineno:
            text = code_lines[frame.lineno - 1].strip() if 0 < frame.lineno <= len(code_lines) else ""
            lines.append(f"line {frame.lineno}: {text}"[:300])
    return {
        "type": type(exc).__name__[:100],
        "message": str(exc)[:500],
        "lines": lines[-10:],
    }


def write_results(status: str, error) -> None:
    payload = {
        "status": status,
        "error": error,
        "values": VALUES,
        "tables": TABLES,
        "chart_labels": CHART_LABELS,
        "stdout": STDOUT.value(),
        "stderr": STDERR.value(),
        "stdout_truncated": STDOUT.truncated or STDERR.truncated,
    }
    try:
        text = json.dumps(payload, allow_nan=False)
    except (TypeError, ValueError) as exc:
        text = json.dumps(
            {
                "status": "code_error",
                "error": {"type": "SerializationError", "message": str(exc)[:300], "lines": []},
                "values": [], "tables": [], "chart_labels": [],
                "stdout": "", "stderr": "", "stdout_truncated": False,
            }
        )
    temporary = os.path.join(OUT, "results.tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(temporary, os.path.join(OUT, "results.json"))


def main() -> None:
    with open("/job/analysis.py", encoding="utf-8") as handle:
        code = handle.read()
    code_lines = code.splitlines()

    sys.stdout = STDOUT
    sys.stderr = STDERR
    status, error = "succeeded", None
    try:
        exec(compile(code, "analysis.py", "exec"), build_namespace())
    except BaseException as exc:  # noqa: BLE001 - report every failure of the analysis code
        status, error = "code_error", describe_error(exc, code_lines)
    write_results(status, error)


main()