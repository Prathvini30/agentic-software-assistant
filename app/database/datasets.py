"""Database helpers for uploaded datasets. Functions flush; the caller's session_scope commits."""
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import Dataset, DatasetStatus


def create_dataset(
    session: Session, filename: str, file_format: str, size_bytes: int, sha256: str
) -> Dataset:
    record = Dataset(
        original_filename=filename[:255],
        file_format=file_format,
        size_bytes=size_bytes,
        sha256=sha256,
        status=DatasetStatus.UPLOADED,
    )
    session.add(record)
    session.flush()
    return record


def set_status(session: Session, dataset_id: int, status: DatasetStatus) -> Dataset:
    record = session.get(Dataset, dataset_id)
    if record is None:
        raise ValueError(f"Dataset {dataset_id} does not exist.")
    record.status = status
    session.flush()
    return record


def finish_dataset(
    session: Session,
    dataset_id: int,
    status: DatasetStatus,
    error: str | None = None,
    profile: dict | None = None,
) -> Dataset:
    record = session.get(Dataset, dataset_id)
    if record is None:
        raise ValueError(f"Dataset {dataset_id} does not exist.")
    record.status = status
    record.error = error[:2000] if error else None
    if profile is not None:
        record.profile_json = profile
        record.row_count = profile["row_count"]
        record.column_count = profile["column_count"]
    if status == DatasetStatus.PROFILED:
        record.profiled_at = datetime.now(timezone.utc)
    session.flush()
    return record


def get_dataset(session: Session, dataset_id: int) -> Dataset | None:
    return session.get(Dataset, dataset_id)


def list_datasets(session: Session, limit: int = 50) -> list[Dataset]:
    return list(
        session.scalars(select(Dataset).order_by(Dataset.id.desc()).limit(limit)).all()
    )