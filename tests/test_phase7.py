import io
import json
import subprocess

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.agents import testing_agent
from app.agents.base import AgentError
from app.database.db import init_db, make_engine
from app.database.models import Approval, ApprovalDecision, TestRunResult
from app.sandbox import docker_runner as dr
from app.tools import test_runner as runner_tools
from app.workflow.graph import build_graph
from app.workflow.routing import all_tests_passed
from app.workflow.runner import run_workflow


# ---------- helpers ----------
def _summary(passed=0, failed=0, error=0, skipped=0, results=None, collect_errors=None):
    return {
        "exit_code": 0,
        "duration": 0.5,
        "counts": {"passed": passed, "failed": failed, "error": error, "skipped": skipped},
        "results": results or [],
        "collect_errors": collect_errors or [],
    }


def _run(summary=None, exit_code=0, timed_out=False, stdout="", stderr=""):
    return dr.SandboxRun(
        exit_code=None if timed_out else exit_code,
        timed_out=timed_out,
        duration_seconds=1.5,
        stdout=stdout,
        stderr=stderr,
        summary=summary,
        truncated=False,
    )


def _line(nonce, data):
    return f"@@RESULT:{nonce}@@{json.dumps(data)}@@END@@"


def _passing_result(**overrides):
    result = {
        "total": 1, "passed": 1, "failed": 0, "errors": 0, "simulated": False,
        "duration_seconds": 0.1, "timed_out": False, "stdout": "", "stderr": "",
    }
    result.update(overrides)
    return result


# ---------- command construction ----------
def test_command_contains_isolation_flags():
    cmd = dr.build_command("C:\\proj", "agentic-sbx-x", "nonce123", dr.SandboxLimits(), dr.IMAGE)

    def value_after(flag):
        return cmd[cmd.index(flag) + 1]

    assert cmd[:3] == ["docker", "run", "--rm"]
    assert value_after("--network") == "none"
    assert "--read-only" in cmd
    assert value_after("--cap-drop") == "ALL"
    assert value_after("--security-opt") == "no-new-privileges"
    assert value_after("--user") == "65534:65534"
    assert value_after("--pull") == "never"
    assert value_after("--memory") == value_after("--memory-swap") == "256m"
    mount = value_after("--mount")
    assert mount.endswith("target=/work,readonly")
    assert "source=C:\\proj" in mount
    assert "SANDBOX_NONCE=nonce123" in cmd
    assert cmd[-2:] == ["python", "/opt/harness/runner.py"]
    for forbidden in ("--privileged", "-v", "--volume", "--network=host", "sh", "bash"):
        assert forbidden not in cmd


# ---------- output parsing ----------
def test_parse_output_reads_result_and_strips_marker():
    out = "some output\n" + _line("abc", _summary(passed=2)) + "\n"
    summary, text = dr.parse_output(out, "abc")
    assert summary["counts"]["passed"] == 2
    assert "@@RESULT" not in text
    assert "some output" in text


def test_parse_output_ignores_wrong_nonce():
    summary, text = dr.parse_output(_line("guess", _summary(passed=99)), "real")
    assert summary is None
    assert "@@RESULT:guess" in text  # stays visible as plain output


def test_parse_output_rejects_malformed_results():
    bad_json = "@@RESULT:abc@@{not json@@END@@"
    negative = _line("abc", {"counts": {"passed": -1, "failed": 0, "error": 0, "skipped": 0}})
    missing = _line("abc", {"counts": {"passed": 1}})
    not_a_dict = _line("abc", [1, 2, 3])
    for out in (bad_json, negative, missing, not_a_dict, ""):
        assert dr.parse_output(out, "abc")[0] is None


def test_parse_output_last_valid_marker_wins():
    out = _line("abc", _summary(passed=1)) + "\n" + _line("abc", _summary(passed=5))
    assert dr.parse_output(out, "abc")[0]["counts"]["passed"] == 5


# ---------- bounded output capture ----------
def test_capture_keeps_only_head_and_tail():
    data = b"H" * 100 + b"M" * 1_000_000 + b"T" * 50
    cap = dr._Capture(io.BytesIO(data), head_limit=100, tail_limit=50)
    cap.run()
    text = cap.text()
    assert cap.truncated
    assert text.startswith("H" * 100)
    assert text.endswith("T" * 50)
    assert len(text) < 300


def test_capture_small_output_is_complete():
    cap = dr._Capture(io.BytesIO(b"hello"), head_limit=100, tail_limit=50)
    cap.run()
    assert cap.text() == "hello"
    assert not cap.truncated


# ---------- check_sandbox ----------
def _fake_run(codes):
    iterator = iter(codes)

    def fake(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, next(iterator), stdout="", stderr="")

    return fake


def test_check_sandbox_docker_missing(monkeypatch):
    def boom(*args, **kwargs):
        raise FileNotFoundError()

    monkeypatch.setattr(dr.subprocess, "run", boom)
    ok, message = dr.check_sandbox()
    assert not ok and "not installed" in message


def test_check_sandbox_docker_not_running(monkeypatch):
    monkeypatch.setattr(dr.subprocess, "run", _fake_run([1]))
    ok, message = dr.check_sandbox()
    assert not ok and "not running" in message


def test_check_sandbox_image_missing(monkeypatch):
    monkeypatch.setattr(dr.subprocess, "run", _fake_run([0, 1]))
    ok, message = dr.check_sandbox()
    assert not ok and "docker build" in message


def test_check_sandbox_ready(monkeypatch):
    monkeypatch.setattr(dr.subprocess, "run", _fake_run([0, 0]))
    assert dr.check_sandbox() == (True, "ok")


# ---------- run_in_sandbox input checks (no Docker needed) ----------
def test_run_rejects_missing_folder(tmp_path):
    with pytest.raises(dr.SandboxError):
        dr.run_in_sandbox(tmp_path / "does-not-exist")


def test_run_rejects_commas_in_path(tmp_path):
    folder = tmp_path / "a,b"
    folder.mkdir()
    with pytest.raises(dr.SandboxError):
        dr.run_in_sandbox(folder)


def test_run_reports_missing_docker_cli(monkeypatch, tmp_path):
    def boom(*args, **kwargs):
        raise FileNotFoundError()

    monkeypatch.setattr(dr.subprocess, "Popen", boom)
    with pytest.raises(dr.SandboxError):
        dr.run_in_sandbox(tmp_path)


# ---------- turning a run into a test result ----------
def test_clean_run_counts_as_passed():
    run = _run(_summary(passed=3, results=[["t::a", "passed", ""]] * 3))
    result = runner_tools.build_test_result(run, expected_min=3)
    assert (result["total"], result["passed"], result["failed"], result["errors"]) == (3, 3, 0, 0)
    assert result["simulated"] is False
    assert all_tests_passed({"test_result": result})


def test_parametrized_tests_may_exceed_declared_count():
    result = runner_tools.build_test_result(_run(_summary(passed=5)), expected_min=3)
    assert all_tests_passed({"test_result": result})


def test_failures_are_reported():
    run = _run(
        _summary(
            passed=2,
            failed=1,
            results=[["t::a", "passed", ""], ["t::b", "failed", "assert 1 == 2"]],
        ),
        exit_code=1,
    )
    result = runner_tools.build_test_result(run, expected_min=3)
    assert result["failed"] == 1 and result["errors"] == 0
    assert result["failures"][0]["test"] == "t::b"
    assert not all_tests_passed({"test_result": result})


def test_timeout_is_never_a_pass():
    result = runner_tools.build_test_result(_run(timed_out=True))
    assert result["timed_out"] is True
    assert result["errors"] == 1
    assert "time limit" in result["notes"][0]
    assert not all_tests_passed({"test_result": result})


def test_missing_results_are_never_a_pass():
    result = runner_tools.build_test_result(_run(summary=None, exit_code=137))
    assert result["errors"] == 1
    assert "137" in result["notes"][0]
    assert not all_tests_passed({"test_result": result})


def test_no_tests_collected_is_an_error():
    result = runner_tools.build_test_result(_run(_summary(), exit_code=5))
    assert result["errors"] == 1
    assert "No tests were collected" in result["notes"][0]
    assert not all_tests_passed({"test_result": result})


def test_collection_errors_count_as_errors():
    summary = _summary(collect_errors=[["test_a.py", "ImportError: no module"]])
    result = runner_tools.build_test_result(_run(summary, exit_code=2))
    assert result["errors"] == 1 and result["total"] == 1
    assert result["failures"][0]["message"].startswith("Collection error")
    assert not all_tests_passed({"test_result": result})


def test_skipped_tests_do_not_count_as_passing():
    summary = _summary(passed=1, skipped=1, results=[["t::s", "skipped", "reason"]])
    result = runner_tools.build_test_result(_run(summary))
    assert result["passed"] == 1 and result["errors"] == 1
    assert not all_tests_passed({"test_result": result})


def test_declared_tests_that_did_not_run_are_errors():
    result = runner_tools.build_test_result(_run(_summary(passed=2)), expected_min=3)
    assert result["errors"] == 1 and result["total"] == 3
    assert "did not run" in result["notes"][0]
    assert not all_tests_passed({"test_result": result})


def test_nonzero_exit_code_without_failures_is_not_a_pass():
    result = runner_tools.build_test_result(_run(_summary(passed=3), exit_code=2))
    assert result["errors"] == 1
    assert not all_tests_passed({"test_result": result})


def test_output_and_failures_are_bounded():
    results = [[f"t::{i}", "failed", "boom"] for i in range(50)]
    run = _run(_summary(failed=50, results=results), exit_code=1, stdout="x" * 50_000)
    result = runner_tools.build_test_result(run)
    assert len(result["failures"]) == runner_tools.MAX_FAILURES
    assert len(result["stdout"]) < 20_100


# ---------- testing agent (sandbox mocked) ----------
def _state(**overrides):
    state = {
        "project_id": 7,
        "tests_written": True,
        "workspace_path": "somewhere",
        "execution_approved": True,
        "test_cases": [{"name": "a"}, {"name": "b"}],
    }
    state.update(overrides)
    return state


def _forbid(*args, **kwargs):
    raise AssertionError("must not be called")


def test_agent_refuses_without_approval(monkeypatch):
    monkeypatch.setattr(testing_agent, "check_sandbox", _forbid)
    monkeypatch.setattr(testing_agent, "run_project_tests", _forbid)
    with pytest.raises(AgentError) as info:
        testing_agent.run_tests(_state(execution_approved=False))
    assert "not approved" in str(info.value)


def test_agent_refuses_without_real_tests(monkeypatch):
    monkeypatch.setattr(testing_agent, "run_project_tests", _forbid)
    with pytest.raises(AgentError):
        testing_agent.run_tests(_state(tests_written=False))
    with pytest.raises(AgentError):
        testing_agent.run_tests(_state(workspace_path=""))


def test_agent_fails_safely_when_sandbox_unavailable(monkeypatch):
    monkeypatch.setattr(testing_agent, "check_sandbox", lambda: (False, "Docker is not running"))
    monkeypatch.setattr(testing_agent, "run_project_tests", _forbid)
    with pytest.raises(AgentError) as info:
        testing_agent.run_tests(_state())
    assert "Sandbox unavailable" in str(info.value)


def test_agent_returns_result_and_history(monkeypatch, tmp_path):
    captured = {}

    def fake_run(folder, expected_min=0, limits=None):
        captured["folder"] = folder
        captured["expected"] = expected_min
        return runner_tools.build_test_result(_run(_summary(passed=2)), expected_min)

    monkeypatch.setattr(testing_agent, "check_sandbox", lambda: (True, "ok"))
    monkeypatch.setattr(testing_agent, "project_dir", lambda pid: tmp_path)
    monkeypatch.setattr(testing_agent, "run_project_tests", fake_run)

    update = testing_agent.run_tests(_state())
    assert captured == {"folder": tmp_path, "expected": 2}
    assert update["test_history"] == [update["test_result"]]
    assert "2/2 passed" in update["log"][0]


def test_agent_wraps_sandbox_errors(monkeypatch, tmp_path):
    def broken(*args, **kwargs):
        raise dr.SandboxError("image vanished")

    monkeypatch.setattr(testing_agent, "check_sandbox", lambda: (True, "ok"))
    monkeypatch.setattr(testing_agent, "project_dir", lambda pid: tmp_path)
    monkeypatch.setattr(testing_agent, "run_project_tests", broken)
    with pytest.raises(AgentError) as info:
        testing_agent.run_tests(_state())
    assert "image vanished" in str(info.value)


# ---------- graph and runner ----------
def test_graph_fails_safely_when_sandbox_unavailable(monkeypatch):
    monkeypatch.setattr(testing_agent, "check_sandbox", lambda: (False, "Docker is not running"))

    def code(state):
        return {"files": {"a.py": "x = 1\n"}, "workspace_path": "w", "code_generations": 1, "log": []}

    def tests(state):
        return {
            "test_files": {"test_a.py": "def test_a():\n    assert 1\n"},
            "test_cases": [{"name": "test_a", "category": "positive", "file": "test_a.py"}],
            "tests_written": True,
            "log": [],
        }

    graph = build_graph(
        nodes={"generate_code": code, "generate_tests": tests, "run_tests": testing_agent.run_tests}
    )
    final = graph.invoke(
        {
            "project_id": 1,
            "project_name": "Demo",
            "requirement_text": "x",
            "language": "python",
            "max_attempts": 3,
            "sim": {},
            "execution_approved": True,
        },
        config={"recursion_limit": 60},
    )
    assert final["status"] == "failed"
    assert "Sandbox unavailable" in final["error"]
    assert "test_result" not in final


def _factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def test_runner_stores_real_sandbox_results_only():
    factory = _factory()
    real = runner_tools.build_test_result(
        _run(_summary(passed=2, failed=1, results=[["t::x", "failed", "boom"]]), exit_code=1)
    )

    def real_run(state):
        return {"test_result": real, "test_history": [real], "log": []}

    final = run_workflow(
        "Demo", "req", max_attempts=1, nodes={"run_tests": real_run}, session_factory=factory
    )
    with factory() as session:
        rows = session.scalars(select(TestRunResult).order_by(TestRunResult.attempt_no)).all()
        assert len(rows) == len(final["test_history"]) == 2
        assert [r.attempt_no for r in rows] == [0, 1]
        assert all((r.total, r.passed, r.failed, r.errors) == (3, 2, 1, 0) for r in rows)


def test_runner_does_not_store_simulated_results():
    factory = _factory()
    run_workflow("Demo", "req", max_attempts=3, session_factory=factory)
    with factory() as session:
        assert session.scalars(select(TestRunResult)).all() == []


@pytest.mark.parametrize(
    "approved, expected",
    [(True, ApprovalDecision.APPROVED), (False, ApprovalDecision.REJECTED)],
)
def test_runner_records_execution_approval(approved, expected):
    factory = _factory()
    seen = {}

    def fake_run(state):
        seen["approved"] = state.get("execution_approved")
        result = _passing_result()
        return {"test_result": result, "test_history": [result], "log": []}

    run_workflow(
        "Demo", "req", max_attempts=1, nodes={"run_tests": fake_run},
        session_factory=factory, execution_approved=approved,
    )
    assert seen["approved"] is approved
    with factory() as session:
        rows = session.scalars(select(Approval)).all()
        assert [r.decision for r in rows] == [expected]


def test_runner_records_no_approval_when_nothing_real_runs():
    factory = _factory()
    run_workflow("Demo", "req", max_attempts=1, session_factory=factory)
    with factory() as session:
        assert session.scalars(select(Approval)).all() == []


# ---------- REAL sandbox tests (skipped unless Docker and the image are ready) ----------
SANDBOX_OK, SANDBOX_MESSAGE = dr.check_sandbox()
needs_sandbox = pytest.mark.skipif(not SANDBOX_OK, reason=f"sandbox not ready: {SANDBOX_MESSAGE}")


def _execute(tmp_path, tests, **limit_kwargs):
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (tmp_path / "test_calc.py").write_text(tests, encoding="utf-8")
    return dr.run_in_sandbox(tmp_path, limits=dr.SandboxLimits(**limit_kwargs))


@pytest.mark.docker
@needs_sandbox
def test_sandbox_detects_pass_and_fail(tmp_path):
    tests = (
        "from calc import add\n\n"
        "def test_ok():\n    assert add(1, 2) == 3\n\n"
        "def test_bad():\n    assert add(1, 2) == 4\n"
    )
    run = _execute(tmp_path, tests)
    assert run.summary is not None and not run.timed_out
    assert run.summary["counts"]["passed"] == 1
    assert run.summary["counts"]["failed"] == 1
    result = runner_tools.build_test_result(run, expected_min=2)
    assert result["failed"] == 1
    assert not all_tests_passed({"test_result": result})


@pytest.mark.docker
@needs_sandbox
def test_sandbox_all_passing(tmp_path):
    tests = "from calc import add\n\ndef test_ok():\n    assert add(1, 2) == 3\n"
    result = runner_tools.build_test_result(_execute(tmp_path, tests), expected_min=1)
    assert all_tests_passed({"test_result": result})


@pytest.mark.docker
@needs_sandbox
def test_sandbox_blocks_network(tmp_path):
    tests = (
        "import socket\nimport pytest\n\n"
        "def test_no_network():\n"
        "    with pytest.raises(OSError):\n"
        "        socket.create_connection(('1.1.1.1', 53), timeout=3)\n"
    )
    run = _execute(tmp_path, tests)
    assert run.summary["counts"]["passed"] == 1


@pytest.mark.docker
@needs_sandbox
def test_sandbox_is_read_only_and_not_root(tmp_path):
    tests = (
        "import os\nimport pytest\n\n"
        "def test_project_folder_is_read_only():\n"
        "    with pytest.raises(OSError):\n"
        "        open('/work/hacked.txt', 'w')\n\n"
        "def test_root_filesystem_is_read_only():\n"
        "    with pytest.raises(OSError):\n"
        "        open('/etc/hacked', 'w')\n\n"
        "def test_not_root():\n"
        "    assert os.getuid() != 0\n"
    )
    run = _execute(tmp_path, tests)
    assert run.summary["counts"]["passed"] == 3
    assert not (tmp_path / "hacked.txt").exists()


@pytest.mark.docker
@needs_sandbox
def test_sandbox_stops_infinite_loops_and_removes_container(tmp_path):
    run = _execute(tmp_path, "def test_loop():\n    while True:\n        pass\n", timeout_seconds=10)
    assert run.timed_out
    result = runner_tools.build_test_result(run)
    assert not all_tests_passed({"test_result": result})
    leftovers = subprocess.run(
        ["docker", "ps", "-a", "--filter", f"name={dr.CONTAINER_PREFIX}", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
    ).stdout.split()
    assert leftovers == []


@pytest.mark.docker
@needs_sandbox
def test_sandbox_ignores_forged_result_lines(tmp_path):
    forged = (
        '@@RESULT:guess@@{"counts": {"passed": 99, "failed": 0, "error": 0, "skipped": 0}, '
        '"results": [], "collect_errors": []}@@END@@'
    )
    tests = f"def test_forger():\n    print({forged!r})\n    assert False, 'boom'\n"
    run = _execute(tmp_path, tests)
    assert run.summary["counts"]["failed"] == 1
    assert run.summary["counts"]["passed"] == 0


@pytest.mark.docker
@needs_sandbox
def test_sandbox_memory_hog_is_not_a_pass(tmp_path):
    tests = "def test_hog():\n    data = b'x' * (900 * 1024 * 1024)\n    assert len(data) > 0\n"
    run = _execute(tmp_path, tests, memory_mb=128, timeout_seconds=60)
    result = runner_tools.build_test_result(run, expected_min=1)
    assert not all_tests_passed({"test_result": result})