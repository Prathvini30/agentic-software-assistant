"""Parent process inside the analysis container.

Reads the result-line nonce from STDIN (so it is never in any environment), runs child.py
as a separate process with a clean environment, enforces the run time limit, validates
chart files, and prints ONE nonce-marked result line. Anything the analysis code prints
stays inside the child's captured streams and is returned as data.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time

NONCE = sys.stdin.readline().strip()
if not NONCE:
    sys.stderr.write("missing nonce\n")
    sys.exit(2)

OUT = "/tmp/out"
WORK = "/tmp/work"
MAX_RESULT_BYTES = 8_000_000
MAX_CHART_BYTES = 600_000
MAX_CHARTS = 4
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
CHART_NAME = re.compile(r"chart_(\d+)\.png")
SAFE_LABEL = re.compile(r"[A-Za-z][A-Za-z0-9_ .\-]{0,99}")


def emit(payload: dict) -> None:
    try:
        line = json.dumps(payload, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        line = json.dumps(
            {"ok": False, "code": "internal_error", "error": str(exc)[:300]},
            separators=(",", ":"),
        )
    print("\n@@RESULT:" + NONCE + "@@" + line + "@@END@@", flush=True)


def read_results():
    path = os.path.join(OUT, "results.json")
    try:
        if os.path.getsize(path) > MAX_RESULT_BYTES:
            return None
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read_charts(labels) -> list:
    found = []
    for name in os.listdir(OUT):
        match = CHART_NAME.fullmatch(name)
        if match:
            found.append((int(match.group(1)), name))
    charts = []
    for index, name in sorted(found)[:MAX_CHARTS]:
        path = os.path.join(OUT, name)
        try:
            if os.path.getsize(path) > MAX_CHART_BYTES:
                continue
            with open(path, "rb") as handle:
                raw = handle.read()
        except OSError:
            continue
        if not raw.startswith(PNG_MAGIC):
            continue
        label = labels[index] if index < len(labels) else None
        if not isinstance(label, str) or not SAFE_LABEL.fullmatch(label):
            label = f"chart_{index}"
        charts.append({"label": label, "png_base64": base64.b64encode(raw).decode("ascii")})
    return charts


def tail_lines(path: str, limit: int = 2000) -> list:
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - limit))
            text = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    return [line[:300] for line in text.strip().splitlines()[-8:]]


def main() -> None:
    run_timeout = int(os.environ["RUN_TIMEOUT"])
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(WORK, exist_ok=True)
    try:
        shutil.copytree("/opt/mpl_cache", "/tmp/mpl")
    except OSError:
        pass

    env = {
        key: os.environ[key]
        for key in ("DATASET_FORMAT", "MAX_ROWS", "MAX_COLS", "MAX_XLSX_BYTES")
        if key in os.environ
    }
    env.update(
        {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": "/tmp",
            "MPLCONFIGDIR": "/tmp/mpl",
            "MPLBACKEND": "Agg",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": "/opt/harness",
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
            "OUT_DIR": OUT,
        }
    )

    stderr_path = os.path.join(OUT, "child_stderr.txt")
    started = time.monotonic()
    timed_out = False
    with open(stderr_path, "wb") as stderr_file:
        child = subprocess.Popen(
            [sys.executable, "/opt/harness/child.py"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stderr_file,
            env=env,
            cwd=WORK,
        )
        try:
            child.wait(timeout=run_timeout)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            timed_out = True
    duration = round(time.monotonic() - started, 3)

    data = None if timed_out else read_results()
    if timed_out:
        status = "timeout"
        error = {
            "type": "Timeout",
            "message": f"The analysis ran longer than {run_timeout} seconds and was stopped.",
            "lines": [],
        }
        data = {}
    elif data is None:
        status = "crashed"
        error = {
            "type": "Crashed",
            "message": (
                f"The analysis process ended unexpectedly (exit code {child.returncode}); "
                "it may have run out of memory."
            ),
            "lines": tail_lines(stderr_path),
        }
        data = {}
    else:
        status = data.get("status")
        error = data.get("error")

    emit(
        {
            "ok": True,
            "run": {
                "status": status,
                "error": error,
                "values": data.get("values", []),
                "tables": data.get("tables", []),
                "charts": [] if timed_out else read_charts(data.get("chart_labels", [])),
                "stdout": data.get("stdout", ""),
                "stderr": data.get("stderr", ""),
                "stdout_truncated": bool(data.get("stdout_truncated", False)),
                "duration_seconds": duration,
            },
        }
    )


main()