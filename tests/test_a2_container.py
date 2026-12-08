import base64
import dataclasses
import subprocess

import pandas as pd
import pytest

from app.analysis.executor import analysis_env, interpret_run
from app.sandbox import analysis_runner as ar
from app.sandbox.common import CONTAINER_PREFIX
from app.sandbox.job_runner import check_job_image
from app.utils.config import get_settings
from scripts.make_sample_data import write_sample
from scripts.run_analysis import DEMO_CODE

IMAGE_OK, IMAGE_MESSAGE = check_job_image()
pytestmark = [
    pytest.mark.docker,
    pytest.mark.skipif(not IMAGE_OK, reason=f"analysis image not ready: {IMAGE_MESSAGE}"),
]


def _execute(tmp_path, code, csv_text=None, **limit_changes):
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    if csv_text is None:
        write_sample(data_dir / "data.csv")
    else:
        (data_dir / "data.csv").write_text(csv_text, encoding="utf-8")
    limits = dataclasses.replace(ar.ANALYSIS_LIMITS, **limit_changes)
    env = analysis_env(get_settings(), "csv", limits)
    status, run, error = interpret_run(ar.run_analysis_job(data_dir, code, env, limits))
    return status, run, error, data_dir


def test_numbers_come_from_code_and_match_an_independent_computation(tmp_path):
    status, run, error, data_dir = _execute(tmp_path, DEMO_CODE)
    assert status == "succeeded", error

    frame = pd.read_csv(data_dir / "data.csv").drop_duplicates()
    revenue = frame["quantity"] * frame["unit_price"] * (1 - frame["discount"].fillna(0))
    values = {item["label"]: item["value"] for item in run["values"]}
    assert values["total_rows_after_dedup"] == len(frame) == 1000
    assert values["total_revenue"] == pytest.approx(round(float(revenue.sum()), 2), rel=1e-9)

    table = run["tables"][0]
    assert table["label"] == "revenue_by_region" and table["row_count"] == 4
    assert table["rows"][0][1] >= table["rows"][-1][1]  # sorted, largest first
    chart = run["charts"][0]
    assert base64.b64decode(chart["png_base64"]).startswith(b"\x89PNG")


def test_errors_are_reported_with_line_numbers_and_partial_results(tmp_path):
    code = 'emit_value("before", 1)\nraise ValueError("boom")\n'
    status, run, error, _ = _execute(tmp_path, code, csv_text="a\n1\n")
    assert status == "code_error" and error.startswith("ValueError: boom")
    assert run["error"]["lines"][0].startswith("line 2:")
    assert run["values"] == [{"label": "before", "value": 1}]


def test_import_guard_and_missing_builtins_work_at_runtime(tmp_path):
    status, run, _, _ = _execute(tmp_path, "import os\n", csv_text="a\n1\n")
    assert status == "code_error" and run["error"]["type"] == "ImportError"
    status, run, _, _ = _execute(tmp_path, 'open("/data/data.csv")\n', csv_text="a\n1\n")
    assert status == "code_error" and run["error"]["type"] == "NameError"


def test_network_is_blocked(tmp_path):
    status, run, error, _ = _execute(
        tmp_path, 'pd.read_csv("http://1.1.1.1/x.csv")\n', csv_text="a\n1\n"
    )
    assert status == "code_error", error


def test_data_and_root_filesystem_are_read_only(tmp_path):
    status, _, error, data_dir = _execute(
        tmp_path, 'pd.DataFrame({"a": [1]}).to_csv("/data/hacked.csv")\n', csv_text="a\n1\n"
    )
    assert status == "code_error", error
    assert not (data_dir / "hacked.csv").exists()

    status, _, error, _ = _execute(
        tmp_path, 'pd.DataFrame({"a": [1]}).to_csv("/etc/hacked.csv")\n', csv_text="a\n1\n"
    )
    assert status == "code_error", error
    status, _, error, _ = _execute(
        tmp_path, 'pd.DataFrame({"a": [1]}).to_csv("/job/hacked.csv")\n', csv_text="a\n1\n"
    )
    assert status == "code_error", error


def test_infinite_loops_are_stopped_and_no_container_survives(tmp_path):
    status, run, _, _ = _execute(
        tmp_path, "while True:\n    pass\n", csv_text="a\n1\n", timeout_seconds=15
    )
    assert status == "timeout"
    leftovers = subprocess.run(
        ["docker", "ps", "-a", "--filter", f"name={CONTAINER_PREFIX}", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
    ).stdout.split()
    assert leftovers == []


def test_memory_hogs_never_count_as_success(tmp_path):
    status, _, _, _ = _execute(
        tmp_path,
        "data = np.ones(200_000_000)\nemit_value('size', int(data.size))\n",
        csv_text="a\n1\n",
        memory_mb=256,
        timeout_seconds=40,
    )
    assert status in ("crashed", "code_error")


def test_forged_result_lines_are_just_text(tmp_path):
    forged = '@@RESULT:guess@@{"ok": true, "run": {}}@@END@@'
    code = f'print({forged!r})\nemit_value("real", 1)\n'
    status, run, _, _ = _execute(tmp_path, code, csv_text="a\n1\n")
    assert status == "succeeded"
    assert run["values"] == [{"label": "real", "value": 1}]
    assert "@@RESULT:guess" in run["stdout"]  # captured as data, never interpreted


def test_output_is_bounded(tmp_path):
    status, run, _, _ = _execute(tmp_path, 'print("x" * 1_000_000)\n', csv_text="a\n1\n")
    assert status == "succeeded"
    assert run["stdout_truncated"] is True and len(run["stdout"]) <= 20_200


def test_emit_functions_reject_bad_results(tmp_path):
    cases = {
        'emit_value("bad", float("nan"))': "ValueError",
        'emit_value("a", 1)\nemit_value("a", 2)': "ValueError",
        'emit_table("big", pd.DataFrame({"a": range(100)}))': "ValueError",
        'emit_value("obj", [1, 2])': "ValueError",
        'emit_chart("none")': "ValueError",
    }
    for code, expected in cases.items():
        status, run, _, _ = _execute(tmp_path, code + "\n", csv_text="a\n1\n")
        assert status == "code_error" and run["error"]["type"] == expected, code