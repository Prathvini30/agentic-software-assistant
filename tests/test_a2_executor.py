import base64
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import sessionmaker

from app.analysis.executor import (
    AnalysisInputError,
    ApprovalRequired,
    interpret_run,
    run_analysis,
)
from app.analysis.profiler import ProfileError, ProfileLimits, load_frame, profile_file
from app.database import datasets
from app.database.db import init_db, make_engine, session_scope
from app.database.models import DatasetStatus
from app.sandbox import analysis_runner as ar
from app.sandbox.common import SandboxError, SandboxLimits
from app.sandbox.job_runner import JobRun
from app.schemas.analysis import AnalysisRun
from app.tools import dataset_store

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 20).decode()
GOOD_CODE = 'emit_value("total", 42)\n'


def _payload(**overrides):
    payload = {
        "status": "succeeded",
        "error": None,
        "values": [{"label": "total", "value": 42}],
        "tables": [{"label": "t", "columns": ["a", "b"], "rows": [[1, "x"], [2, None]], "row_count": 2}],
        "charts": [{"label": "c", "png_base64": PNG}],
        "stdout": "",
        "stderr": "",
        "stdout_truncated": False,
        "duration_seconds": 0.5,
    }
    payload.update(overrides)
    return payload


def _job(result=None, timed_out=False):
    return JobRun(
        exit_code=None if timed_out else 0,
        timed_out=timed_out,
        duration_seconds=0.2,
        stdout="",
        stderr="",
        result=result,
        truncated=False,
    )


def _runner(result=None, timed_out=False, seen=None):
    def run(folder, code, file_format):
        if seen is not None:
            seen.update(folder=Path(folder), code=code, fmt=file_format)
        return _job(result, timed_out)

    return run


@pytest.fixture
def factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


def _dataset(factory, tmp_path, status=DatasetStatus.PROFILED, with_file=True):
    with session_scope(factory) as session:
        record = datasets.create_dataset(session, "d.csv", "csv", 10, "0" * 64)
        datasets.finish_dataset(session, record.id, status, profile={"row_count": 1, "column_count": 1})
        dataset_id = record.id
    if with_file:
        dataset_store.write_dataset_file(dataset_id, "csv", b"a\n1\n", root=tmp_path / "uploads")
    return dataset_id


def _run(factory, tmp_path, dataset_id, code=GOOD_CODE, approved=True, runner=None):
    return run_analysis(
        dataset_id,
        code,
        approved=approved,
        session_factory=factory,
        uploads_root=tmp_path / "uploads",
        runner=runner,
    )


# ---------- approval and input checks ----------
@pytest.mark.parametrize("approved", [False, None, 1, "yes"])
def test_nothing_runs_without_explicit_approval(factory, tmp_path, approved):
    dataset_id = _dataset(factory, tmp_path)

    def must_not_run(folder, code, fmt):
        raise AssertionError("must not run")

    with pytest.raises(ApprovalRequired):
        _run(factory, tmp_path, dataset_id, approved=approved, runner=must_not_run)


def test_unknown_unprofiled_and_missing_file_datasets_are_refused(factory, tmp_path):
    with pytest.raises(AnalysisInputError):
        _run(factory, tmp_path, 999)
    uploaded = _dataset(factory, tmp_path, status=DatasetStatus.UPLOADED)
    with pytest.raises(AnalysisInputError):
        _run(factory, tmp_path, uploaded)
    no_file = _dataset(factory, tmp_path, with_file=False)
    with pytest.raises(AnalysisInputError):
        _run(factory, tmp_path, no_file)


def test_unsafe_code_is_rejected_before_the_sandbox(factory, tmp_path):
    dataset_id = _dataset(factory, tmp_path)

    def must_not_run(folder, code, fmt):
        raise AssertionError("must not run")

    outcome = _run(factory, tmp_path, dataset_id, code="import os\n", runner=must_not_run)
    assert outcome.status == "rejected" and outcome.run is None
    assert any("'os'" in issue for issue in outcome.issues)


# ---------- outcomes ----------
def test_successful_run(factory, tmp_path):
    dataset_id = _dataset(factory, tmp_path)
    seen = {}
    outcome = _run(factory, tmp_path, dataset_id, runner=_runner({"ok": True, "run": _payload()}, seen=seen))
    assert outcome.status == "succeeded" and outcome.error is None
    assert outcome.run["values"] == [{"label": "total", "value": 42}]
    assert outcome.run["tables"][0]["row_count"] == 2
    assert seen["fmt"] == "csv" and seen["code"] == GOOD_CODE
    assert seen["folder"].name == f"dataset_{dataset_id}"


def test_code_error_keeps_partial_results_and_error_details(factory, tmp_path):
    dataset_id = _dataset(factory, tmp_path)
    error = {"type": "ZeroDivisionError", "message": "division by zero", "lines": ["line 2: x = 1 / 0"]}
    result = {"ok": True, "run": _payload(status="code_error", error=error, tables=[], charts=[])}
    outcome = _run(factory, tmp_path, dataset_id, runner=_runner(result))
    assert outcome.status == "code_error"
    assert outcome.error == "ZeroDivisionError: division by zero"
    assert outcome.run["error"]["lines"] == ["line 2: x = 1 / 0"]
    assert outcome.run["values"][0]["label"] == "total"


def test_timeout_crash_failure_and_sandbox_errors(factory, tmp_path):
    dataset_id = _dataset(factory, tmp_path)
    assert _run(factory, tmp_path, dataset_id, runner=_runner(timed_out=True)).status == "timeout"
    assert _run(factory, tmp_path, dataset_id, runner=_runner(None)).status == "crashed"
    failed = _run(
        factory, tmp_path, dataset_id,
        runner=_runner({"ok": False, "code": "internal_error", "error": "boom"}),
    )
    assert failed.status == "failed" and "boom" in failed.error

    def broken(folder, code, fmt):
        raise SandboxError("Sandbox unavailable: Docker is not running")

    unavailable = _run(factory, tmp_path, dataset_id, runner=broken)
    assert unavailable.status == "failed" and "Docker" in unavailable.error


def test_invalid_results_are_never_trusted(factory, tmp_path):
    dataset_id = _dataset(factory, tmp_path)
    forged = _payload(values=[{"label": "total", "value": float("nan")}])
    outcome = _run(factory, tmp_path, dataset_id, runner=_runner({"ok": True, "run": forged}))
    assert outcome.status == "failed" and "validation" in outcome.error and outcome.run is None
    assert interpret_run(_job({"ok": True}))[0] == "failed"


# ---------- result schema ----------
@pytest.mark.parametrize(
    "mutation",
    [
        {"values": [{"label": "1bad", "value": 1}]},
        {"values": [{"label": "x", "value": [1, 2]}]},
        {"values": [{"label": "x", "value": float("inf")}]},
        {"values": [{"label": "x", "value": "a" * 2000}]},
        {"values": [{"label": "dup", "value": 1}, {"label": "dup", "value": 2}]},
        {"tables": [{"label": "t", "columns": ["a"], "rows": [[1, 2]], "row_count": 1}]},
        {"tables": [{"label": "t", "columns": ["a"], "rows": [[1]], "row_count": 5}]},
        {"tables": [{"label": "t", "columns": ["a"], "rows": [[i] for i in range(51)], "row_count": 51}]},
        {"charts": [{"label": "c", "png_base64": base64.b64encode(b"not a png").decode()}]},
        {"charts": [{"label": "c", "png_base64": "%%%"}]},
        {"status": "succeeded", "error": {"type": "E", "message": "m", "lines": []}},
        {"status": "weird"},
    ],
)
def test_schema_rejects_bad_results(mutation):
    with pytest.raises(ValidationError):
        AnalysisRun.model_validate(_payload(**mutation))


def test_schema_accepts_a_good_result():
    assert AnalysisRun.model_validate(_payload()).values[0].value == 42


def test_labels_must_be_unique_across_kinds():
    clash = _payload(values=[{"label": "same", "value": 1}], tables=[
        {"label": "same", "columns": ["a"], "rows": [[1]], "row_count": 1}
    ])
    with pytest.raises(ValidationError):
        AnalysisRun.model_validate(clash)


# ---------- command construction ----------
def test_command_has_isolation_flags_and_no_nonce():
    cmd = ar.build_analysis_command(
        "C:\\data", "C:\\job", "agentic-sbx-x", {"MAX_ROWS": "10"}, SandboxLimits(tmp_mb=64)
    )

    def after(flag):
        return cmd[cmd.index(flag) + 1]

    assert after("--network") == "none" and "--read-only" in cmd and "-i" in cmd
    assert after("--cap-drop") == "ALL" and after("--user") == "65534:65534"
    assert after("--security-opt") == "no-new-privileges" and after("--pull") == "never"
    assert after("--memory") == after("--memory-swap")
    mounts = [cmd[i + 1] for i, part in enumerate(cmd) if part == "--mount"]
    assert len(mounts) == 2 and all(m.endswith(",readonly") for m in mounts)
    assert any("target=/data" in m for m in mounts) and any("target=/job" in m for m in mounts)
    assert not any("SANDBOX_NONCE" in part for part in cmd)
    assert cmd[-2:] == ["python", "/opt/harness/harness.py"]
    for forbidden in ("--privileged", "-v", "--volume", "sh", "bash"):
        assert forbidden not in cmd


@pytest.mark.parametrize("env", [{"max_rows": "1"}, {"MAX_ROWS": "1; rm"}, {"MAX_ROWS": ""}])
def test_environment_settings_are_validated(env):
    with pytest.raises(SandboxError):
        ar.build_analysis_command("C:\\d", "C:\\j", "n", env, SandboxLimits())


def test_run_input_checks(tmp_path):
    with pytest.raises(SandboxError):
        ar.run_analysis_job(tmp_path / "missing", "x = 1", {})
    comma = tmp_path / "a,b"
    comma.mkdir()
    with pytest.raises(SandboxError):
        ar.run_analysis_job(comma, "x = 1", {})


# ---------- load_frame ----------
def test_load_frame_matches_the_profile(tmp_path):
    path = tmp_path / "d.csv"
    path.write_text("a;b\n1;x\n2;y\n", encoding="utf-8")
    limits = ProfileLimits(100, 10, 10**7)
    frame = load_frame(str(path), "csv", limits)
    assert list(frame.columns) == ["a", "b"]
    assert len(frame) == profile_file(str(path), "csv", limits)["row_count"] == 2


def test_load_frame_enforces_limits(tmp_path):
    path = tmp_path / "d.csv"
    path.write_text("a\n1\n2\n3\n", encoding="utf-8")
    with pytest.raises(ProfileError) as info:
        load_frame(str(path), "csv", ProfileLimits(2, 10, 10**7))
    assert info.value.code == "too_many_rows"
    with pytest.raises(ProfileError):
        load_frame(str(path), "xls", ProfileLimits(100, 10, 10**7))