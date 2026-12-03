"""Safe file access for generated projects.

Every write is confined to workspace/project_<id>/. All paths and sizes are
validated BEFORE anything is written, so a bad batch writes nothing.
"""
from pathlib import Path

from app.utils.config import get_settings
from app.utils.paths import MAX_FILE_BYTES, MAX_FILES, safe_relative_path


class FileSafetyError(ValueError):
    """Raised when a path, size or count violates the safety rules."""


def _workspace_root(root: Path | str | None) -> Path:
    return Path(root).resolve() if root else get_settings().workspace_dir.resolve()


def project_dir(project_id: int, root: Path | str | None = None) -> Path:
    if not isinstance(project_id, int) or isinstance(project_id, bool) or project_id <= 0:
        raise FileSafetyError("project_id must be a positive integer")
    return _workspace_root(root) / f"project_{project_id}"


def _target(project_id: int, rel_path: str, root: Path | str | None) -> Path:
    try:
        rel = safe_relative_path(rel_path)
    except ValueError as exc:
        raise FileSafetyError(str(exc)) from exc

    base = project_dir(project_id, root).resolve()
    target = (base / rel).resolve()
    if not target.is_relative_to(base):
        raise FileSafetyError(f"path escapes the project folder: {rel_path!r}")
    return target


def write_files(
    project_id: int, files: dict[str, str], root: Path | str | None = None
) -> list[str]:
    """Write files into the project folder. Returns the sorted relative paths."""
    if not files:
        raise FileSafetyError("No files to write.")
    if len(files) > MAX_FILES:
        raise FileSafetyError(f"Too many files (limit {MAX_FILES}).")

    prepared: dict[str, tuple[Path, str]] = {}
    for rel, content in files.items():
        target = _target(project_id, rel, root)
        if not isinstance(content, str):
            raise FileSafetyError(f"Content of {rel!r} must be text.")
        if len(content.encode("utf-8")) > MAX_FILE_BYTES:
            raise FileSafetyError(f"{rel!r} is larger than {MAX_FILE_BYTES} bytes.")
        prepared[rel] = (target, content)

    for rel in sorted(prepared):
        target, content = prepared[rel]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")
    return sorted(prepared)


def read_file(project_id: int, rel_path: str, root: Path | str | None = None) -> str:
    return _target(project_id, rel_path, root).read_text(encoding="utf-8")


def list_files(project_id: int, root: Path | str | None = None) -> list[str]:
    base = project_dir(project_id, root)
    if not base.exists():
        return []
    return sorted(
        p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()
    )