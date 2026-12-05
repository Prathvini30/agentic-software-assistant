"""Test harness that runs INSIDE the sandbox container.

It runs pytest on /work, collects per-test outcomes with a small plugin and
prints ONE result line, marked with a random nonce supplied by the host.
"""
import json
import os
import sys
import time

# Remove the nonce from this process's environment before any test code loads.
NONCE = os.environ.pop("SANDBOX_NONCE", "")

import pytest  # noqa: E402


class Collector:
    def __init__(self):
        self.results = {}
        self.collect_errors = []

    def pytest_collectreport(self, report):
        if report.failed:
            self.collect_errors.append([str(report.nodeid), (report.longreprtext or "")[-600:]])

    def pytest_runtest_logreport(self, report):
        nodeid = report.nodeid
        text = (report.longreprtext or "")[-600:]
        if report.when == "setup":
            if report.failed:
                self.results[nodeid] = ["error", text]
            elif report.skipped:
                self.results[nodeid] = ["skipped", "skipped or xfail at setup"]
        elif report.when == "call":
            if report.passed and not hasattr(report, "wasxfail"):
                self.results[nodeid] = ["passed", ""]
            elif report.failed:
                self.results[nodeid] = ["failed", text]
            else:
                self.results[nodeid] = ["skipped", "skipped, xfail or xpass"]
        elif report.when == "teardown":
            if report.failed and self.results.get(nodeid, [""])[0] == "passed":
                self.results[nodeid] = ["error", text]


collector = Collector()
started = time.time()
exit_code = 3
try:
    exit_code = int(
        pytest.main(
            ["-q", "-p", "no:cacheprovider", "--tb=short", "--color=no", "--disable-warnings"],
            plugins=[collector],
        )
    )
except BaseException as exc:  # noqa: BLE001 - always report something
    collector.collect_errors.append(["runner", "pytest crashed: %r" % (exc,)])

counts = {"passed": 0, "failed": 0, "error": 0, "skipped": 0}
for outcome, _message in collector.results.values():
    counts[outcome] += 1

summary = {
    "exit_code": exit_code,
    "duration": round(time.time() - started, 3),
    "counts": counts,
    "results": [[k, v[0], v[1]] for k, v in list(collector.results.items())[:500]],
    "collect_errors": collector.collect_errors[:20],
}
sys.stdout.flush()
print("\n@@RESULT:" + NONCE + "@@" + json.dumps(summary) + "@@END@@")
sys.stdout.flush()