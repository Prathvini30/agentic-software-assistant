"""Validation of relative file paths that came from an LLM (untrusted input)."""
import re

MAX_FILES = 20
MAX_FILE_BYTES = 50_000
MAX_PATH_CHARS = 200

_ALLOWED = re.compile(r"[A-Za-z0-9_\-./]+")
_RESERVED = {"con", "prn", "aux", "nul"}
_RESERVED |= {f"com{i}" for i in range(1, 10)}
_RESERVED |= {f"lpt{i}" for i in range(1, 10)}


def safe_relative_path(path: str, suffixes: tuple[str, ...] = (".py",)) -> str:
    """Return the path unchanged if it is safe, otherwise raise ValueError."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError("path must be a non-empty string")
    if len(path) > MAX_PATH_CHARS:
        raise ValueError("path is too long")
    if not _ALLOWED.fullmatch(path):
        raise ValueError(f"path contains unsafe characters: {path!r}")
    if path.startswith("/"):
        raise ValueError(f"absolute paths are not allowed: {path!r}")

    for part in path.split("/"):
        if part in ("", ".", ".."):
            raise ValueError(f"unsafe path segment in {path!r}")
        if part.startswith("."):
            raise ValueError(f"hidden files are not allowed: {path!r}")
        if part.endswith("."):
            raise ValueError(f"unsafe path segment in {path!r}")
        if part.split(".")[0].lower() in _RESERVED:
            raise ValueError(f"reserved file name: {path!r}")

    if not path.endswith(suffixes):
        raise ValueError(f"only {', '.join(suffixes)} files are allowed: {path!r}")
    return path