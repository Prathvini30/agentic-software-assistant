"""Self-test of the Docker sandbox, with NO LLM calls.

    python -m scripts.check_sandbox

Expected: 2 passed, 1 failed. The failure is deliberate and proves failures are detected.
"""
import tempfile
from pathlib import Path

from app.sandbox.docker_runner import check_sandbox, run_in_sandbox
from app.tools.test_runner import build_test_result

SOURCE = "def add(a, b):\n    return a + b\n"

TESTS = '''import socket

import pytest
from calc import add


def test_add_passes():
    assert add(2, 3) == 5


def test_deliberate_failure():
    assert add(2, 2) == 5


def test_network_is_blocked():
    with pytest.raises(OSError):
        socket.create_connection(("1.1.1.1", 53), timeout=3)
'''


def main() -> None:
    ok, message = check_sandbox()
    print(f"Sandbox check: {message}")
    if not ok:
        return

    with tempfile.TemporaryDirectory() as folder:
        Path(folder, "calc.py").write_text(SOURCE, encoding="utf-8")
        Path(folder, "test_calc.py").write_text(TESTS, encoding="utf-8")
        run = run_in_sandbox(folder)

    result = build_test_result(run, expected_min=3)
    print(
        f"Total {result['total']} | passed {result['passed']} | failed {result['failed']} "
        f"| errors {result['errors']} | {result['duration_seconds']}s | timed out: {result['timed_out']}"
    )
    for note in result["notes"]:
        print(f"Note: {note}")
    for failure in result["failures"]:
        last_line = failure["message"].strip().splitlines()[-1] if failure["message"].strip() else ""
        print(f"  - [{failure['outcome']}] {failure['test']}: {last_line}")


if __name__ == "__main__":
    main()