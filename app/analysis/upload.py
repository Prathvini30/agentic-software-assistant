"""Validation of uploaded files. Uploads are untrusted: nothing is parsed here beyond
cheap structural checks. Real parsing happens inside the sandbox."""
import hashlib
import io
import os
import re
import zipfile
from dataclasses import dataclass

ALLOWED_EXTENSIONS = {".csv": "csv", ".xlsx": "xlsx"}
MAX_NAME_CHARS = 100
MAX_ARCHIVE_MEMBERS = 2000
SNIFF_BYTES = 65536
MAX_CONTROL_RATIO = 0.01


class UploadRejected(ValueError):
    """The upload violates a rule. The message is safe to show to the user."""


@dataclass(frozen=True)
class ValidatedUpload:
    display_name: str
    file_format: str
    size_bytes: int
    sha256: str


def sanitize_filename(name: str) -> str:
    """Keep only a safe display name: no folders, no control or reserved characters."""
    base = re.split(r"[\\/]", name or "")[-1]
    base = "".join(ch for ch in base if ch.isprintable() and ch not in '<>:"|?*')
    return base.strip(" .")[:MAX_NAME_CHARS]


def _check_csv(data: bytes) -> None:
    if b"\x00" in data:
        raise UploadRejected(
            "The file contains binary data. Please upload a plain-text CSV "
            "(UTF-8 is best; UTF-16 files are not supported)."
        )
    head = data[:SNIFF_BYTES]
    if not head.strip():
        raise UploadRejected("The file is empty.")
    control = sum(1 for byte in head if byte < 32 and byte not in (9, 10, 13))
    if control / len(head) > MAX_CONTROL_RATIO:
        raise UploadRejected("The file does not look like a text CSV.")


def _check_xlsx(data: bytes, max_uncompressed_bytes: int) -> None:
    if not data.startswith(b"PK\x03\x04"):
        raise UploadRejected(
            "The file is not a valid .xlsx workbook (password-protected or older .xls files are not supported)."
        )
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise UploadRejected("The file is not a valid .xlsx workbook.")
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ARCHIVE_MEMBERS:
            raise UploadRejected("The workbook contains too many internal parts.")
        names = {info.filename.lower() for info in infos}
        if "[content_types].xml" not in names or "xl/workbook.xml" not in names:
            raise UploadRejected("The file does not look like an Excel workbook.")
        if any(name.endswith("vbaproject.bin") for name in names):
            raise UploadRejected("Workbooks containing macros are not accepted.")
        if any(info.flag_bits & 0x1 for info in infos):
            raise UploadRejected("Encrypted workbooks are not supported.")
        if sum(info.file_size for info in infos) > max_uncompressed_bytes:
            raise UploadRejected("The workbook expands to too much data.")


def validate_upload(
    filename: str,
    data: bytes,
    max_bytes: int,
    max_xlsx_uncompressed_bytes: int,
) -> ValidatedUpload:
    if not isinstance(data, (bytes, bytearray)):
        raise UploadRejected("The upload must be raw bytes.")
    data = bytes(data)

    display_name = sanitize_filename(filename)
    if not display_name:
        raise UploadRejected("The file needs a name.")
    extension = os.path.splitext(display_name)[1].lower()
    file_format = ALLOWED_EXTENSIONS.get(extension)
    if file_format is None:
        raise UploadRejected("Only .csv and .xlsx files are accepted.")

    if len(data) == 0:
        raise UploadRejected("The file is empty.")
    if len(data) > max_bytes:
        raise UploadRejected(f"The file is larger than the {max_bytes // (1024 * 1024)} MB limit.")

    if file_format == "csv":
        _check_csv(data)
    else:
        _check_xlsx(data, max_xlsx_uncompressed_bytes)

    return ValidatedUpload(
        display_name=display_name,
        file_format=file_format,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )