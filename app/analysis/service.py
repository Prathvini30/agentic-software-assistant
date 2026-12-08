"""Dataset ingestion: validate -> store -> profile in the sandbox -> validate -> save."""
from dataclasses import dataclass

from pydantic import ValidationError

from app.analysis.upload import validate_upload
from app.database import datasets
from app.database.db import get_sessionmaker, session_scope
from app.database.models import DatasetStatus
from app.sandbox.docker_runner import SandboxError, SandboxLimits
from app.sandbox.job_runner import JobRun, check_job_image, run_job
from app.schemas.dataset import DatasetProfile
from app.tools import dataset_store
from app.utils.config import Settings, get_settings


@dataclass(frozen=True)
class IngestResult:
    dataset_id: int
    status: str
    profile: dict | None
    error: str | None


def _sandbox_runner(settings: Settings):
    def run(folder, file_format: str) -> JobRun:
        ok, message = check_job_image()
        if not ok:
            raise SandboxError(f"Sandbox unavailable: {message}")
        env = {
            "DATASET_FORMAT": file_format,
            "MAX_ROWS": str(settings.max_dataset_rows),
            "MAX_COLS": str(settings.max_dataset_columns),
            "MAX_XLSX_BYTES": str(settings.max_xlsx_uncompressed_bytes),
        }
        limits = SandboxLimits(
            timeout_seconds=settings.profile_timeout_seconds,
            memory_mb=settings.profile_memory_mb,
            tail_bytes=1_000_000,  # a 200-column profile is large; the result line must survive
        )
        return run_job(folder, env, limits)

    return run


def _interpret(run: JobRun, settings: Settings):
    """Turn a job run into (status, profile, error). Nothing is invented here."""
    if run.timed_out:
        return DatasetStatus.FAILED, None, "Profiling exceeded the time limit and was stopped."
    result = run.result
    if result is None:
        return (
            DatasetStatus.FAILED,
            None,
            "Profiling produced no result (the file may need more memory than the sandbox allows).",
        )
    if not result.get("ok"):
        code = str(result.get("code", "error"))
        message = str(result.get("error", "The dataset was rejected."))
        status = DatasetStatus.FAILED if code == "internal_error" else DatasetStatus.REJECTED
        return status, None, f"{code}: {message}"[:1000]

    try:
        profile = DatasetProfile.model_validate(result.get("profile"))
    except ValidationError as exc:
        errors = exc.errors()
        detail = errors[0].get("msg", "invalid profile") if errors else "invalid profile"
        return DatasetStatus.FAILED, None, f"The profile failed validation: {detail}"[:1000]

    if profile.row_count > settings.max_dataset_rows or profile.column_count > settings.max_dataset_columns:
        return DatasetStatus.REJECTED, None, "too_large: the dataset exceeds the configured limits."
    return DatasetStatus.PROFILED, profile.model_dump(), None


def _finish(factory, dataset_id: int, status: DatasetStatus, error=None, profile=None) -> IngestResult:
    with session_scope(factory) as session:
        datasets.finish_dataset(session, dataset_id, status, error=error, profile=profile)
    return IngestResult(dataset_id, status.value, profile, error)


def ingest_dataset(
    filename: str,
    data: bytes,
    *,
    session_factory=None,
    uploads_root=None,
    runner=None,
) -> IngestResult:
    """Validate, store and profile an upload.

    Raises UploadRejected for invalid uploads (nothing is stored). Every later problem is
    recorded on the dataset row and returned as a result, so nothing fails silently.
    `runner` can be replaced in tests; by default profiling runs in the Docker sandbox.
    """
    settings = get_settings()
    upload = validate_upload(
        filename,
        data,
        max_bytes=settings.max_upload_bytes,
        max_xlsx_uncompressed_bytes=settings.max_xlsx_uncompressed_bytes,
    )
    factory = session_factory or get_sessionmaker()

    with session_scope(factory) as session:
        record = datasets.create_dataset(
            session, upload.display_name, upload.file_format, upload.size_bytes, upload.sha256
        )
        dataset_id = record.id

    try:
        folder = dataset_store.write_dataset_file(
            dataset_id, upload.file_format, data, root=uploads_root
        )
    except (OSError, dataset_store.DatasetStoreError) as exc:
        return _finish(factory, dataset_id, DatasetStatus.FAILED, f"Could not store the file: {exc}")

    with session_scope(factory) as session:
        datasets.set_status(session, dataset_id, DatasetStatus.PROFILING)

    run_profile = runner or _sandbox_runner(settings)
    try:
        run = run_profile(folder, upload.file_format)
    except SandboxError as exc:
        return _finish(factory, dataset_id, DatasetStatus.FAILED, str(exc))

    status, profile, error = _interpret(run, settings)
    return _finish(factory, dataset_id, status, error, profile)