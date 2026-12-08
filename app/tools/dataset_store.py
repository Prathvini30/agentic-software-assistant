"""Stores uploaded datasets under uploads/dataset_<id>/data.<csv|xlsx>.

The user's filename is never used on disk, so path tricks in names are irrelevant.
The folder contains only the data file, and that folder is what the sandbox mounts.
"""
import shutil
from pathlib import Path

from app.utils.config import get_settings

FORMATS = {"csv", "xlsx"}


class DatasetStoreError(ValueError):
    """Raised when an id or format violates the storage rules."""


def _root(root: Path | str | None) -> Path:
    return Path(root).resolve() if root else get_settings().uploads_dir.resolve()


def dataset_dir(dataset_id: int, root: Path | str | None = None) -> Path:
    if not isinstance(dataset_id, int) or isinstance(dataset_id, bool) or dataset_id <= 0:
        raise DatasetStoreError("dataset_id must be a positive integer")
    base = _root(root)
    folder = (base / f"dataset_{dataset_id}").resolve()
    if not folder.is_relative_to(base):
        raise DatasetStoreError("dataset folder escapes the uploads directory")
    return folder


def write_dataset_file(
    dataset_id: int, file_format: str, data: bytes, root: Path | str | None = None
) -> Path:
    """Write the file and return the FOLDER (the thing that gets mounted)."""
    if file_format not in FORMATS:
        raise DatasetStoreError(f"unsupported format: {file_format!r}")
    folder = dataset_dir(dataset_id, root)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"data.{file_format}").write_bytes(data)
    return folder


def delete_dataset_files(dataset_id: int, root: Path | str | None = None) -> None:
    shutil.rmtree(dataset_dir(dataset_id, root), ignore_errors=True)