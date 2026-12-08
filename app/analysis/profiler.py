"""Deterministic dataset profiling.

Standalone on purpose: it imports only the standard library, pandas and numpy, so the
same file runs on the host (unit tests) and inside the analysis container.
Every number in the profile is computed by pandas. No LLM is involved.
"""
import csv

import zipfile
import warnings
import zipfile
from dataclasses import dataclass

import numpy as np
import pandas as pd
from pandas.api import types as pdt

SAMPLE_VALUES = 3
TOP_VALUES = 5
MAX_NAME_CHARS = 100
MAX_VALUE_CHARS = 60
MAX_SHEETS_LISTED = 20
MAX_ARCHIVE_MEMBERS = 2000
TEXT_THRESHOLD = 0.98  # share of values that must parse for a text column to become numeric/datetime
DATETIME_SAMPLE_SIZE = 5000
BOOLEAN_WORDS = {"true", "false", "yes", "no"}
TRUE_WORDS = {"true", "yes"}
DELIMITERS = [",", ";", "\t", "|"]
ENCODINGS = ["utf-8-sig", "cp1252", "latin-1"]
HEAD_BYTES = 65536


class ProfileError(Exception):
    """The dataset cannot be profiled (a problem with the data, not with the system)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ProfileLimits:
    max_rows: int = 200_000
    max_columns: int = 200
    max_xlsx_uncompressed_bytes: int = 50 * 1024 * 1024


# ---------- small helpers ----------
def _clip(value, limit: int) -> str:
    text = str(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _py(value):
    """Convert numpy/pandas scalars to plain JSON-safe Python values."""
    if value is None:
        return None
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (np.floating, float)):
        number = float(value)
        return number if np.isfinite(number) else None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    return value


def _pct(part: int, whole: int) -> float:
    return round(100.0 * part / whole, 4) if whole else 0.0


# ---------- reading ----------
def detect_delimiter(text: str) -> str:
    """Pick the delimiter that appears a consistent, non-zero number of times per line."""
    lines = [line for line in text.splitlines() if line.strip()][:20]
    best, best_score = ",", (False, 0)
    for delimiter in DELIMITERS:
        counts = [line.count(delimiter) for line in lines]
        if not counts or min(counts) == 0:
            continue
        score = (len(set(counts)) == 1, min(counts))
        if score > best_score:
            best, best_score = delimiter, score
    return best


def _check_row_widths(path: str, encoding: str, delimiter: str, max_rows: int) -> int:
    """Reject files where a data row has MORE fields than the header.

    pandas would silently shift such rows (it turns the extra leading fields into an index),
    producing confident but wrong statistics. Returns the number of rows with FEWER fields
    (pandas pads those with missing values).
    """
    width = None
    data_rows = 0
    short_rows = 0
    try:
        with open(path, "r", encoding=encoding, newline="") as handle:
            reader = csv.reader(handle, delimiter=delimiter)
            for row in reader:
                if not row:
                    continue  # blank line
                if width is None:
                    width = len(row)  # the header
                    continue
                data_rows += 1
                if data_rows > max_rows + 1:
                    break  # enough rows to know the limit is exceeded
                if len(row) > width:
                    raise ProfileError(
                        "ragged_rows",
                        f"Line {reader.line_num} has {len(row)} fields but the header has {width}. "
                        "The file may have an unquoted delimiter inside a value or a trailing "
                        "delimiter on some rows.",
                    )
                if len(row) < width:
                    short_rows += 1
    except csv.Error as exc:
        raise ProfileError("parse_error", f"The file could not be parsed as CSV: {_clip(exc, 200)}")
    return short_rows


def _read_csv(path: str, limits: ProfileLimits):
    with open(path, "rb") as handle:
        head = handle.read(HEAD_BYTES)
    if not head.strip():
        raise ProfileError("empty_dataset", "The file is empty.")

    for encoding in ENCODINGS:
        delimiter = detect_delimiter(head.decode(encoding, errors="replace"))
        try:
            short_rows = _check_row_widths(path, encoding, delimiter, limits.max_rows)
            frame = pd.read_csv(
                path,
                sep=delimiter,
                encoding=encoding,
                nrows=limits.max_rows + 1,
                low_memory=False,
            )
        except UnicodeDecodeError:
            continue  # try the next encoding
        except pd.errors.EmptyDataError:
            raise ProfileError("empty_dataset", "The file contains no data.")
        except (pd.errors.ParserError, ValueError) as exc:
            raise ProfileError("parse_error", f"The file could not be parsed as CSV: {_clip(exc, 200)}")
        return frame, encoding, delimiter, short_rows
    raise ProfileError("parse_error", "The text encoding of the file could not be determined.")

def _read_excel(path: str, limits: ProfileLimits):
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ARCHIVE_MEMBERS:
                raise ProfileError("unsafe_file", "The workbook contains too many internal parts.")
            if sum(info.file_size for info in infos) > limits.max_xlsx_uncompressed_bytes:
                raise ProfileError("file_too_large", "The workbook expands to too much data.")
    except zipfile.BadZipFile:
        raise ProfileError("parse_error", "The file is not a valid .xlsx workbook.")

    try:
        with pd.ExcelFile(path, engine="openpyxl") as workbook:
            names = [str(name) for name in workbook.sheet_names]
            if not names:
                raise ProfileError("empty_dataset", "The workbook has no sheets.")
            frame = workbook.parse(sheet_name=0, nrows=limits.max_rows + 1)
    except ProfileError:
        raise
    except Exception as exc:  # openpyxl raises many different exception types
        raise ProfileError("parse_error", f"The workbook could not be read: {_clip(exc, 200)}")
    return frame, names


# ---------- column classification ----------
def _numeric_kind(values: pd.Series) -> str:
    if pdt.is_integer_dtype(values):
        return "integer"
    numbers = values.astype("float64")
    finite = numbers[np.isfinite(numbers)]
    if len(finite) > 0 and bool((finite == np.floor(finite)).all()):
        return "integer"  # e.g. whole numbers stored as float because of missing values
    return "float"


def _to_datetime(series: pd.Series):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            parsed = pd.to_datetime(series, errors="coerce", format="mixed", utc=True)
        return parsed.dt.tz_convert(None)
    except (ValueError, TypeError, OverflowError):
        return None


def _classify(non_null: pd.Series):
    """Return (kind, values used for statistics, extra facts about the column)."""
    if len(non_null) == 0:
        return "empty", non_null, {}
    if pdt.is_bool_dtype(non_null):
        return "boolean", non_null, {}
    if pdt.is_datetime64_any_dtype(non_null):
        return "datetime", non_null, {}
    if pdt.is_numeric_dtype(non_null):
        return _numeric_kind(non_null), non_null, {}

    text = non_null.astype(str).str.strip()
    lowered = text.str.lower()
    if bool(lowered.isin(BOOLEAN_WORDS).all()):
        return "boolean", lowered.isin(TRUE_WORDS), {"parsed_from_text": True}

    numeric = pd.to_numeric(text, errors="coerce")
    parsed_ok = numeric.notna()
    if float(parsed_ok.mean()) >= TEXT_THRESHOLD:
        values = numeric[parsed_ok]
        return (
            _numeric_kind(values),
            values,
            {"parsed_from_text": True, "coerced_non_numeric": int((~parsed_ok).sum())},
        )

    # Only attempt dates when EVERY value looks date-like (digits, sensible length).
    looks_like_date = text.str.len().between(6, 40) & text.str.contains(r"\d")
    if bool(looks_like_date.all()):
        sample = _to_datetime(text.head(DATETIME_SAMPLE_SIZE))
        if sample is not None and float(sample.notna().mean()) >= TEXT_THRESHOLD:
            parsed = _to_datetime(text)
            if parsed is not None:
                parsed_ok = parsed.notna()
                return (
                    "datetime",
                    parsed[parsed_ok],
                    {"parsed_from_text": True, "coerced_non_datetime": int((~parsed_ok).sum())},
                )
    return "text", text, {}


# ---------- statistics ----------
def _numeric_stats(values: pd.Series) -> dict:
    numbers = values.astype("float64")
    stats = {"infinite": int(np.isinf(numbers).sum())}
    finite = numbers[np.isfinite(numbers)]
    if len(finite) == 0:
        return stats
    stats.update(
        {
            "min": _py(finite.min()),
            "max": _py(finite.max()),
            "mean": _py(finite.mean()),
            "median": _py(finite.median()),
            "std": _py(finite.std(ddof=1)) if len(finite) > 1 else None,
            "q1": _py(finite.quantile(0.25)),
            "q3": _py(finite.quantile(0.75)),
            "sum": _py(finite.sum()),
            "zeros": int((finite == 0).sum()),
            "negatives": int((finite < 0).sum()),
        }
    )
    return stats


def _datetime_stats(values: pd.Series) -> dict:
    if len(values) == 0:
        return {}
    low, high = values.min(), values.max()
    return {"min": _py(low), "max": _py(high), "span_days": int((high - low).days)}


def _text_stats(values: pd.Series, raw_non_null: pd.Series) -> dict:
    lengths = values.str.len()
    raw = raw_non_null.astype(str)
    top = values.value_counts().head(TOP_VALUES)
    return {
        "min_length": int(lengths.min()),
        "max_length": int(lengths.max()),
        "mean_length": _py(lengths.mean()),
        "whitespace_padded": int((raw != raw.str.strip()).sum()),
        "top_values": [
            {"value": _clip(value, MAX_VALUE_CHARS), "count": int(count)}
            for value, count in top.items()
        ],
    }


def _profile_column(position: int, name, series: pd.Series, n_rows: int) -> dict:
    non_null = series.dropna()
    missing = n_rows - len(non_null)
    kind, values, extra = _classify(non_null)
    unique = int(values.nunique()) if len(values) else 0

    column = {
        "position": position,
        "name": _clip(name, MAX_NAME_CHARS),
        "kind": kind,
        "count": int(len(non_null)),
        "missing": int(missing),
        "missing_pct": _pct(missing, n_rows),
        "unique": unique,
        "unique_pct": _pct(unique, len(values)),
        "constant": bool(len(values) > 0 and unique == 1),
        "all_unique": bool(len(values) > 1 and unique == len(values)),
        "samples": [_clip(value, MAX_VALUE_CHARS) for value in non_null.head(SAMPLE_VALUES)],
    }
    column.update(extra)

    if kind in ("integer", "float"):
        column.update(_numeric_stats(values))
    elif kind == "boolean":
        true_count = int(values.astype(bool).sum())
        column["true_count"] = true_count
        column["false_count"] = int(len(values) - true_count)
    elif kind == "datetime":
        column.update(_datetime_stats(values))
    elif kind == "text":
        column.update(_text_stats(values, non_null))
    return column


# ---------- public API ----------
def profile_frame(frame: pd.DataFrame, limits: ProfileLimits, meta: dict) -> dict:
    n_rows, n_cols = frame.shape
    if n_rows == 0 or n_cols == 0:
        raise ProfileError("empty_dataset", "The dataset has no data rows.")
    if n_rows > limits.max_rows:
        raise ProfileError("too_many_rows", f"The dataset has more than {limits.max_rows} rows.")
    if n_cols > limits.max_columns:
        raise ProfileError(
            "too_many_columns", f"The dataset has {n_cols} columns; the limit is {limits.max_columns}."
        )

    columns = [
        _profile_column(index, frame.columns[index], frame.iloc[:, index], n_rows)
        for index in range(n_cols)
    ]

    notes = []
    unnamed = sum(1 for column in columns if column["name"].startswith("Unnamed:"))
    empty = sum(1 for column in columns if column["kind"] == "empty")
    if unnamed:
        notes.append(f"{unnamed} unnamed column(s): the header cell is missing.")
    if empty:
        notes.append(f"{empty} completely empty column(s).")
    if meta.get("short_rows"):
        notes.append(
            f"{meta['short_rows']} row(s) have fewer fields than the header; missing values were assumed."
        )

    try:
        duplicate_rows = int(frame.duplicated().sum())
    except TypeError:
        duplicate_rows = None

    return {
        "format": meta["format"],
        "encoding": meta.get("encoding"),
        "delimiter": meta.get("delimiter"),
        "sheet_used": meta.get("sheet_used"),
        "sheets": meta.get("sheets", [])[:MAX_SHEETS_LISTED],
        "row_count": int(n_rows),
        "column_count": int(n_cols),
        "duplicate_rows": duplicate_rows,
        "columns": columns,
        "warnings": notes,
    }


def profile_file(path: str, file_format: str, limits: ProfileLimits) -> dict:
    if file_format == "csv":
        frame, encoding, delimiter, short_rows = _read_csv(path, limits)
        meta = {
            "format": "csv",
            "encoding": encoding,
            "delimiter": delimiter,
            "short_rows": short_rows,
        }
    elif file_format == "xlsx":
        frame, names = _read_excel(path, limits)
        meta = {"format": "xlsx", "sheet_used": names[0], "sheets": names}
    else:
        raise ProfileError("unsupported_format", f"Unsupported format: {file_format!r}")
    return profile_frame(frame, limits, meta)



def load_frame(path: str, file_format: str, limits: ProfileLimits) -> pd.DataFrame:
    """Read a dataset exactly as profile_file does (same parsing, same limits).

    Analysis code uses this so it sees the same data that was profiled."""
    if file_format == "csv":
        frame = _read_csv(path, limits)[0]
    elif file_format == "xlsx":
        frame = _read_excel(path, limits)[0]
    else:
        raise ProfileError("unsupported_format", f"Unsupported format: {file_format!r}")
    if len(frame) > limits.max_rows:
        raise ProfileError("too_many_rows", f"The dataset has more than {limits.max_rows} rows.")
    if frame.shape[1] > limits.max_columns:
        raise ProfileError(
            "too_many_columns",
            f"The dataset has {frame.shape[1]} columns; the limit is {limits.max_columns}.",
        )
    return frame