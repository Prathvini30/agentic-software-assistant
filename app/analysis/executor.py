"""Runs analysis code against a profiled dataset: approval -> checks -> sandbox -> validation.

Nothing here invents a result. If the sandbox produced nothing valid, the outcome says so.
"""
from dataclasses import dataclass, replace

from pydantic import ValidationError

from app.analysis.safety import check_analysis_code
from app.database import datasets
from app.database.db import get_sessionmaker, session_scope
from app.database.models import DatasetStatus
from app.sandbox import analysis_runner as runner_module
from app.sandbox.common import SandboxError, SandboxLimits
from app.sandbox.job_runner import JobRun, check_job_image
from app.schemas.analysis import AnalysisRun
from app.tools import dataset_store
from app.utils.config import Settings, get_settings


class ApprovalRequired(PermissionError):
    """Analysis code runs only with explicit approval."""


class AnalysisInputError(ValueError):
    """The request itself is invalid (unknown or unprofiled dataset, ...)."""


@dataclass(frozen=True)
class AnalysisOutcome:
    status: str  # succeeded | code_error | rejected | timeout | crashed | failed
    run: dict | None  # the validated run (values, tables, charts, output) when there is one
    issues: list[str]  # why the code was rejected before running
    error: str | None
    duration_seconds: float


def analysis_env(settings: Settings, file_format: str, limits: SandboxLimits) -> dict:
    return {
        "DATASET_FORMAT": file_format,
        "MAX_ROWS": str(settings.max_dataset_rows),
        "MAX_COLS": str(settings.max_dataset_columns),
        "MAX_XLSX_BYTES": str(settings.max_xlsx_uncompressed_bytes),
        "RUN_TIMEOUT": str(max(5, limits.timeout_seconds - 10)),
    }


def interpret_run(run: JobRun) -> tuple[str, dict | None, str | None]:
    """Turn a raw sandbox run into (status, validated run or None, error text)."""
    if run.timed_out:
        return "timeout", None, "The analysis exceeded the time limit and was stopped."
    result = run.result
    if result is None:
        return "crashed", None, "The analysis produced no result (it may have run out of memory)."
    if not result.get("ok"):
        code = str(result.get("code", "error"))
        return "failed", None, f"{code}: {result.get('error', 'the sandbox reported a problem')}"[:1000]
    try:
        parsed = AnalysisRun.model_validate(result.get("run"))
    except ValidationError as exc:
        errors = exc.errors()
        detail = errors[0].get("msg", "invalid result") if errors else "invalid result"
        return "failed", None, f"The analysis result failed validation: {detail}"[:1000]
    error = f"{parsed.error.type}: {parsed.error.message}" if parsed.error else None
    return parsed.status, parsed.model_dump(), error


def _sandbox_runner(settings: Settings):
    def run(folder, code: str, file_format: str) -> JobRun:
        ok, message = check_job_image()
        if not ok:
            raise SandboxError(f"Sandbox unavailable: {message}")
        limits = replace(
            runner_module.ANALYSIS_LIMITS,
            timeout_seconds=settings.analysis_timeout_seconds,
            memory_mb=settings.analysis_memory_mb,
        )
        env = analysis_env(settings, file_format, limits)
        return runner_module.run_analysis_job(folder, code, env, limits)

    return run


def run_analysis(
    dataset_id: int,
    code: str,
    *,
    approved: bool,
    session_factory=None,
    uploads_root=None,
    runner=None,
) -> AnalysisOutcome:
    if approved is not True:
        raise ApprovalRequired("Analysis code was not approved; nothing was run.")

    factory = session_factory or get_sessionmaker()
    with session_scope(factory) as session:
        record = datasets.get_dataset(session, dataset_id)
        if record is None:
            raise AnalysisInputError(f"Dataset {dataset_id} does not exist.")
        if record.status != DatasetStatus.PROFILED:
            raise AnalysisInputError(
                f"Dataset {dataset_id} is {record.status.value}; only profiled datasets can be analysed."
            )
        file_format = record.file_format

    folder = dataset_store.dataset_dir(dataset_id, uploads_root)
    if not folder.is_dir():
        raise AnalysisInputError(f"The stored file for dataset {dataset_id} is missing.")

    issues = check_analysis_code(code)
    if issues:
        return AnalysisOutcome("rejected", None, issues, "The code failed the safety check.", 0.0)

    settings = get_settings()
    run_code = runner or _sandbox_runner(settings)
    try:
        run = run_code(folder, code, file_format)
    except SandboxError as exc:
        return AnalysisOutcome("failed", None, [], str(exc), 0.0)

    status, parsed, error = interpret_run(run)
    return AnalysisOutcome(status, parsed, [], error, round(run.duration_seconds, 3))