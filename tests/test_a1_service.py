import io
import json
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy.orm import sessionmaker

from app.analysis.profiler import ProfileLimits, profile_file
from app.analysis.service import ingest_dataset
from app.analysis.upload import UploadRejected
from app.database import datasets
from app.database.db import init_db, make_engine
from app.database.models import Dataset, DatasetStatus
from app.sandbox import job_runner as jr
from app.sandbox.docker_runner import SandboxError, SandboxLimits
from app.sandbox.job_runner import JobRun, check_job_image
from app.utils import config

CSV = b"id,amount,when\n1,10.5,2024-01-01\n2,20.0,2024-01-02\n3,30.5,2024-01-03\n"


@pytest.fixture
def factory():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


def _profile_of(tmp_path, data=CSV):
    path = tmp_path / "ref.csv"
    path.write_bytes(data)
    return profile_file(str(path), "csv", ProfileLimits(1000, 50, 10**7))


def _run(result=None, timed_out=False):
    return JobRun(
        exit_code=None if timed_out else 0,
        timed_out=timed_out,
        duration_seconds=0.1,
        stdout="",
        stderr="",
        result=result,
        truncated=False,
    )


def _ingest(factory, tmp_path, runner, name="data.csv", data=CSV):
    return ingest_dataset(name, data, session_factory=factory, uploads_root=tmp_path / "uploads", runner=runner)


def _row(factory, dataset_id):
    with factory() as session:
        return datasets.get_dataset(session, dataset_id)


# ---------- service (sandbox replaced by a fake) ----------
def test_successful_ingest_stores_everything(factory, tmp_path):
    profile = _profile_of(tmp_path)
    seen = {}

    def runner(folder, file_format):
        seen["folder"], seen["format"] = Path(folder), file_format
        return _run({"ok": True, "profile": profile})

    result = _ingest(factory, tmp_path, runner)
    assert result.status == "profiled" and result.error is None
    assert result.profile["row_count"] == 3

    row = _row(factory, result.dataset_id)
    assert row.status == DatasetStatus.PROFILED
    assert (row.row_count, row.column_count) == (3, 3)
    assert row.original_filename == "data.csv" and row.file_format == "csv"
    assert row.size_bytes == len(CSV) and len(row.sha256) == 64
    assert row.profiled_at is not None
    assert row.profile_json["columns"][0]["name"] == "id"
    json.dumps(row.profile_json, allow_nan=False)

    assert seen["format"] == "csv"
    assert [p.name for p in seen["folder"].iterdir()] == ["data.csv"]
    assert seen["folder"].name == f"dataset_{result.dataset_id}"


def test_invalid_upload_stores_nothing(factory, tmp_path):
    def runner(folder, file_format):
        raise AssertionError("must not be called")

    with pytest.raises(UploadRejected):
        _ingest(factory, tmp_path, runner, name="evil.exe", data=b"MZ")
    with factory() as session:
        assert datasets.list_datasets(session) == []
    assert not (tmp_path / "uploads").exists()


def test_data_rejection_is_recorded(factory, tmp_path):
    runner = lambda folder, fmt: _run({"ok": False, "code": "too_many_rows", "error": "Too many rows."})
    result = _ingest(factory, tmp_path, runner)
    assert result.status == "rejected"
    assert result.error.startswith("too_many_rows")
    assert _row(factory, result.dataset_id).status == DatasetStatus.REJECTED


def test_internal_error_is_a_failure_not_a_rejection(factory, tmp_path):
    runner = lambda folder, fmt: _run({"ok": False, "code": "internal_error", "error": "boom"})
    assert _ingest(factory, tmp_path, runner).status == "failed"


def test_timeout_is_a_failure(factory, tmp_path):
    result = _ingest(factory, tmp_path, lambda folder, fmt: _run(timed_out=True))
    assert result.status == "failed" and "time limit" in result.error
    assert result.profile is None


def test_missing_result_is_a_failure(factory, tmp_path):
    result = _ingest(factory, tmp_path, lambda folder, fmt: _run(None))
    assert result.status == "failed" and "no result" in result.error


def test_invalid_profile_is_a_failure(factory, tmp_path):
    bad = _profile_of(tmp_path)
    bad["row_count"] = 999  # inconsistent with the columns' counts
    result = _ingest(factory, tmp_path, lambda folder, fmt: _run({"ok": True, "profile": bad}))
    assert result.status == "failed" and "validation" in result.error
    assert _row(factory, result.dataset_id).profile_json is None


def test_profile_exceeding_configured_limits_is_rejected(factory, tmp_path, monkeypatch):
    monkeypatch.setenv("MAX_DATASET_ROWS", "2")
    config.get_settings.cache_clear()
    profile = _profile_of(tmp_path)  # 3 rows
    result = _ingest(factory, tmp_path, lambda folder, fmt: _run({"ok": True, "profile": profile}))
    assert result.status == "rejected"


def test_sandbox_error_is_recorded(factory, tmp_path):
    def runner(folder, fmt):
        raise SandboxError("Sandbox unavailable: Docker is not running")

    result = _ingest(factory, tmp_path, runner)
    assert result.status == "failed" and "Docker" in result.error
    assert _row(factory, result.dataset_id).status == DatasetStatus.FAILED


def test_each_upload_gets_its_own_folder(factory, tmp_path):
    profile = _profile_of(tmp_path)
    runner = lambda folder, fmt: _run({"ok": True, "profile": profile})
    first = _ingest(factory, tmp_path, runner)
    second = _ingest(factory, tmp_path, runner)
    assert first.dataset_id != second.dataset_id
    assert (tmp_path / "uploads" / f"dataset_{first.dataset_id}" / "data.csv").exists()
    assert (tmp_path / "uploads" / f"dataset_{second.dataset_id}" / "data.csv").exists()


def test_stored_filename_is_never_the_users_filename(factory, tmp_path):
    profile = _profile_of(tmp_path)
    result = _ingest(
        factory, tmp_path, lambda folder, fmt: _run({"ok": True, "profile": profile}), name="../../evil.csv"
    )
    assert _row(factory, result.dataset_id).original_filename == "evil.csv"
    assert not (tmp_path / "evil.csv").exists()
    assert not list(tmp_path.rglob("evil.csv"))


# ---------- job runner (no Docker needed) ----------
def test_job_command_contains_isolation_flags():
    cmd = jr.build_job_command("C:\\data", "agentic-sbx-x", "nonce1", {"MAX_ROWS": "10"}, SandboxLimits())

    def after(flag):
        return cmd[cmd.index(flag) + 1]

    assert after("--network") == "none" and "--read-only" in cmd
    assert after("--cap-drop") == "ALL" and after("--user") == "65534:65534"
    assert after("--security-opt") == "no-new-privileges" and after("--pull") == "never"
    assert after("--memory") == after("--memory-swap")
    mount = after("--mount")
    assert mount.endswith("target=/data,readonly") and "source=C:\\data" in mount
    assert "MAX_ROWS=10" in cmd and "SANDBOX_NONCE=nonce1" in cmd
    assert cmd[-2:] == ["python", "/opt/harness/container_entry.py"]
    for forbidden in ("--privileged", "-v", "--volume", "sh", "bash"):
        assert forbidden not in cmd


@pytest.mark.parametrize(
    "env",
    [{"max_rows": "1"}, {"MAX_ROWS": "1; rm -rf /"}, {"MAX_ROWS": ""}, {"A B": "1"}, {"X": "a b"}],
)
def test_job_env_is_validated(env):
    with pytest.raises(SandboxError):
        jr.build_job_command("C:\\data", "n", "nonce", env, SandboxLimits())


def test_job_output_parsing():
    good = '@@RESULT:abc@@{"ok":true,"profile":{}}@@END@@'
    result, text = jr.parse_job_output("noise\n" + good + "\nmore", "abc")
    assert result == {"ok": True, "profile": {}}
    assert "@@RESULT" not in text and "noise" in text

    assert jr.parse_job_output(good, "other")[0] is None  # wrong nonce
    assert jr.parse_job_output('@@RESULT:abc@@{"ok":1}@@END@@', "abc")[0] is None
    assert jr.parse_job_output("@@RESULT:abc@@{broken@@END@@", "abc")[0] is None
    last = good + '\n@@RESULT:abc@@{"ok":false,"code":"x","error":"y"}@@END@@'
    assert jr.parse_job_output(last, "abc")[0]["ok"] is False


def test_run_job_input_checks(tmp_path):
    with pytest.raises(SandboxError):
        jr.run_job(tmp_path / "missing", {})
    comma = tmp_path / "a,b"
    comma.mkdir()
    with pytest.raises(SandboxError):
        jr.run_job(comma, {})


# ---------- REAL container tests (skipped unless the analysis image is built) ----------
IMAGE_OK, IMAGE_MESSAGE = check_job_image()
needs_image = pytest.mark.skipif(not IMAGE_OK, reason=f"analysis image not ready: {IMAGE_MESSAGE}")


@pytest.mark.docker
@needs_image
def test_real_csv_profile(factory, tmp_path):
    result = ingest_dataset("sales.csv", CSV, session_factory=factory, uploads_root=tmp_path)
    assert result.status == "profiled", result.error
    cols = {c["name"]: c for c in result.profile["columns"]}
    assert result.profile["row_count"] == 3
    assert cols["id"]["kind"] == "integer" and cols["amount"]["kind"] == "float"
    assert cols["when"]["kind"] == "datetime"
    assert cols["amount"]["mean"] == pytest.approx(20.333333, rel=1e-5)


@pytest.mark.docker
@needs_image
def test_real_xlsx_profile(factory, tmp_path):
    buffer = io.BytesIO()
    pd.DataFrame({"a": [1, 2, 3], "b": ["x", "y", "z"]}).to_excel(buffer, index=False)
    result = ingest_dataset("book.xlsx", buffer.getvalue(), session_factory=factory, uploads_root=tmp_path)
    assert result.status == "profiled", result.error
    assert result.profile["format"] == "xlsx" and result.profile["row_count"] == 3


@pytest.mark.docker
@needs_image
def test_real_limits_reject_oversized_data(factory, tmp_path, monkeypatch):
    monkeypatch.setenv("MAX_DATASET_ROWS", "5")
    config.get_settings.cache_clear()
    data = b"a\n" + b"1\n" * 10
    result = ingest_dataset("big.csv", data, session_factory=factory, uploads_root=tmp_path)
    assert result.status == "rejected" and result.error.startswith("too_many_rows")


@pytest.mark.docker
@needs_image
def test_real_container_matches_host_profile(factory, tmp_path):
    result = ingest_dataset("sales.csv", CSV, session_factory=factory, uploads_root=tmp_path)
    host = _profile_of(tmp_path)
    assert result.status == "profiled", result.error
    assert result.profile["row_count"] == host["row_count"]
    assert [c["kind"] for c in result.profile["columns"]] == [c["kind"] for c in host["columns"]]