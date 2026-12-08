import hashlib
import io
import zipfile

import pandas as pd
import pytest

from app.analysis.upload import UploadRejected, sanitize_filename, validate_upload
from app.tools import dataset_store
from app.tools.dataset_store import DatasetStoreError

MAX = 1024 * 1024
XLSX_CAP = 10 * 1024 * 1024


def _validate(name, data, max_bytes=MAX, cap=XLSX_CAP):
    return validate_upload(name, data, max_bytes, cap)


def _xlsx_bytes() -> bytes:
    buffer = io.BytesIO()
    pd.DataFrame({"a": [1, 2], "b": ["x", "y"]}).to_excel(buffer, index=False)
    return buffer.getvalue()


def _zip(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


# ---------- filenames ----------
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("data.csv", "data.csv"),
        ("../../evil.csv", "evil.csv"),
        ("C:\\Users\\me\\report.csv", "report.csv"),
        ("  .hidden.csv ", "hidden.csv"),
        ('we<ir>d:"name".csv', "weirdname.csv"),
        ("a\x00b.csv", "ab.csv"),
        ("", ""),
        ("../", ""),
    ],
)
def test_sanitize_filename(raw, expected):
    assert sanitize_filename(raw) == expected


def test_sanitize_filename_limits_length():
    assert len(sanitize_filename("a" * 500 + ".csv")) <= 100


# ---------- CSV ----------
def test_valid_csv_is_accepted():
    data = b"a,b\n1,2\n"
    upload = _validate("Sales.CSV", data)
    assert upload.file_format == "csv"
    assert upload.size_bytes == len(data)
    assert upload.sha256 == hashlib.sha256(data).hexdigest()
    assert upload.display_name == "Sales.CSV"


@pytest.mark.parametrize("name", ["data.exe", "data.csv.exe", "data", "data.xls", "data.xlsm", ".csv", "data.txt"])
def test_wrong_extensions_are_rejected(name):
    with pytest.raises(UploadRejected):
        _validate(name, b"a,b\n1,2\n")


def test_empty_and_oversized_uploads_are_rejected():
    with pytest.raises(UploadRejected):
        _validate("a.csv", b"")
    with pytest.raises(UploadRejected):
        _validate("a.csv", b"   \n  ")
    with pytest.raises(UploadRejected):
        _validate("a.csv", b"a,b\n" + b"1,2\n" * 1000, max_bytes=100)


def test_binary_and_utf16_csv_are_rejected():
    with pytest.raises(UploadRejected):
        _validate("a.csv", bytes(range(256)) * 10)
    with pytest.raises(UploadRejected):
        _validate("a.csv", "a,b\n1,2\n".encode("utf-16"))


def test_non_bytes_upload_is_rejected():
    with pytest.raises(UploadRejected):
        _validate("a.csv", "a,b\n1,2\n")


def test_missing_name_is_rejected():
    with pytest.raises(UploadRejected):
        _validate("../", b"a,b\n1,2\n")


# ---------- XLSX ----------
def test_valid_xlsx_is_accepted():
    assert _validate("book.xlsx", _xlsx_bytes()).file_format == "xlsx"


def test_xlsx_must_be_a_zip():
    with pytest.raises(UploadRejected):
        _validate("book.xlsx", b"this is not a workbook")


def test_zip_without_workbook_parts_is_rejected():
    with pytest.raises(UploadRejected):
        _validate("book.xlsx", _zip({"hello.txt": b"hi"}))


def test_macro_workbooks_are_rejected():
    data = _zip(
        {"[Content_Types].xml": b"<x/>", "xl/workbook.xml": b"<x/>", "xl/vbaProject.bin": b"MZ"}
    )
    with pytest.raises(UploadRejected):
        _validate("book.xlsx", data)


def test_zip_bomb_is_rejected_by_declared_size():
    data = _zip(
        {"[Content_Types].xml": b"<x/>", "xl/workbook.xml": b"<x/>", "xl/big.bin": b"\x00" * 3_000_000}
    )
    assert len(data) < 100_000  # compresses to almost nothing
    with pytest.raises(UploadRejected):
        _validate("book.xlsx", data, cap=1_000_000)


# ---------- storage ----------
def test_store_writes_fixed_name_in_id_folder(tmp_path):
    folder = dataset_store.write_dataset_file(7, "csv", b"a,b\n1,2\n", root=tmp_path)
    assert folder == (tmp_path / "dataset_7").resolve()
    assert [p.name for p in folder.iterdir()] == ["data.csv"]


@pytest.mark.parametrize("bad_id", [0, -1, "7", True, 1.5, None])
def test_store_rejects_bad_ids(tmp_path, bad_id):
    with pytest.raises(DatasetStoreError):
        dataset_store.write_dataset_file(bad_id, "csv", b"x", root=tmp_path)


@pytest.mark.parametrize("bad_format", ["exe", "../csv", "", "CSV", "csv/x"])
def test_store_rejects_bad_formats(tmp_path, bad_format):
    with pytest.raises(DatasetStoreError):
        dataset_store.write_dataset_file(1, bad_format, b"x", root=tmp_path)


def test_store_delete(tmp_path):
    folder = dataset_store.write_dataset_file(3, "csv", b"a\n1\n", root=tmp_path)
    dataset_store.delete_dataset_files(3, root=tmp_path)
    assert not folder.exists()
    dataset_store.delete_dataset_files(3, root=tmp_path)  # deleting twice is harmless