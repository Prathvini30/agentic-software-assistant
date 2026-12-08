import io
import json
import math
from pathlib import Path

import pandas as pd
import pytest

from app.analysis.profiler import ProfileError, ProfileLimits, detect_delimiter, profile_file
from scripts.make_sample_data import write_sample

LIMITS = ProfileLimits(max_rows=1000, max_columns=50, max_xlsx_uncompressed_bytes=10_000_000)


def _csv(tmp_path, text, encoding="utf-8", name="data.csv"):
    path = tmp_path / name
    path.write_bytes(text.encode(encoding))
    return str(path)


def _profile(tmp_path, text, **kwargs):
    return profile_file(_csv(tmp_path, text, **kwargs), "csv", LIMITS)


def _columns(profile):
    return {column["name"]: column for column in profile["columns"]}


def _error_code(callable_):
    with pytest.raises(ProfileError) as info:
        callable_()
    return info.value.code


# ---------- basics ----------
def test_basic_profile(tmp_path):
    profile = _profile(tmp_path, "id,price,name,active\n1,10.5,a,True\n2,20.0,b,False\n3,,c,True\n")
    assert (profile["row_count"], profile["column_count"]) == (3, 4)
    assert profile["format"] == "csv" and profile["delimiter"] == ","
    cols = _columns(profile)
    assert cols["id"]["kind"] == "integer"
    assert cols["price"]["kind"] == "float"
    assert cols["price"]["missing"] == 1
    assert cols["price"]["min"] == 10.5 and cols["price"]["max"] == 20.0
    assert cols["price"]["mean"] == 15.25
    assert cols["name"]["kind"] == "text"
    assert cols["active"]["kind"] == "boolean"
    assert (cols["active"]["true_count"], cols["active"]["false_count"]) == (2, 1)


def test_numeric_statistics_are_exact(tmp_path):
    profile = _profile(tmp_path, "n\n1\n2\n3\n4\n5\n")
    n = _columns(profile)["n"]
    assert (n["min"], n["max"], n["mean"], n["median"], n["sum"]) == (1, 5, 3, 3, 15)
    assert (n["q1"], n["q3"]) == (2, 4)
    assert n["std"] == pytest.approx(math.sqrt(2.5))
    assert n["zeros"] == 0 and n["negatives"] == 0
    assert n["all_unique"] is True


def test_whole_numbers_with_missing_values_are_integers(tmp_path):
    n = _columns(_profile(tmp_path, "n,m\n1,x\n,y\n3,z\n"))["n"]
    assert n["kind"] == "integer" and n["missing"] == 1


def test_infinite_values_are_counted_and_excluded(tmp_path):
    x = _columns(_profile(tmp_path, "x\n1\ninf\n3\n"))["x"]
    assert x["infinite"] == 1
    assert (x["min"], x["max"]) == (1, 3)


def test_duplicate_rows_are_counted(tmp_path):
    assert _profile(tmp_path, "a,b\n1,x\n1,x\n2,y\n")["duplicate_rows"] == 1


# ---------- reading ----------
def test_delimiter_detection():
    assert detect_delimiter("a;b\n1;2\n3;4\n") == ";"
    assert detect_delimiter("a\tb\n1\t2\n") == "\t"
    assert detect_delimiter("a|b|c\n1|2|3\n") == "|"
    assert detect_delimiter("single\n1\n2\n") == ","


def test_semicolon_csv(tmp_path):
    profile = _profile(tmp_path, "a;b\n1;2\n3;4\n")
    assert profile["delimiter"] == ";" and profile["column_count"] == 2


def test_bom_is_stripped(tmp_path):
    profile = _profile(tmp_path, "\ufeffid,x\n1,2\n")
    assert "id" in _columns(profile)


def test_cp1252_fallback(tmp_path):
    profile = _profile(tmp_path, "city,qty\nZürich,1\nMálaga,2\n", encoding="cp1252")
    assert profile["encoding"] == "cp1252"
    values = {item["value"] for item in _columns(profile)["city"]["top_values"]}
    assert values == {"Zürich", "Málaga"}


# ---------- type inference ----------
def test_numeric_text_with_junk_is_numeric(tmp_path):
    rows = "\n".join(str(i) for i in range(99)) + "\nabc"
    col = _columns(_profile(tmp_path, "v\n" + rows + "\n"))["v"]
    assert col["kind"] == "integer"
    assert col["parsed_from_text"] is True and col["coerced_non_numeric"] == 1


def test_text_with_many_non_numbers_stays_text(tmp_path):
    rows = "\n".join(["1", "2", "abc", "def", "ghi", "jkl"])
    assert _columns(_profile(tmp_path, "v\n" + rows + "\n"))["v"]["kind"] == "text"


def test_date_strings_become_datetime(tmp_path):
    rows = "\n".join(f"2024-01-{day:02d}" for day in range(1, 32))
    col = _columns(_profile(tmp_path, "d\n" + rows + "\n"))["d"]
    assert col["kind"] == "datetime" and col["parsed_from_text"] is True
    assert col["min"].startswith("2024-01-01") and col["max"].startswith("2024-01-31")
    assert col["span_days"] == 30


def test_month_names_are_not_dates(tmp_path):
    assert _columns(_profile(tmp_path, "m\nJan\nFeb\nMar\nApr\n"))["m"]["kind"] == "text"


def test_yes_no_text_is_boolean(tmp_path):
    col = _columns(_profile(tmp_path, "flag\nyes\nno\nYes\n"))["flag"]
    assert col["kind"] == "boolean" and col["true_count"] == 2


# ---------- text statistics ----------
def test_top_values_and_lengths(tmp_path):
    col = _columns(_profile(tmp_path, "x\na\na\nbb\n"))["x"]
    assert col["top_values"][0] == {"value": "a", "count": 2}
    assert (col["min_length"], col["max_length"]) == (1, 2)
    assert col["unique"] == 2


def test_whitespace_padding_is_detected(tmp_path):
    col = _columns(_profile(tmp_path, "x\n a\na \nb\n"))["x"]
    assert col["whitespace_padded"] == 2
    assert col["unique"] == 2  # statistics use stripped values


def test_samples_are_clipped(tmp_path):
    col = _columns(_profile(tmp_path, "x\n" + "z" * 300 + "\nq\n"))["x"]
    assert all(len(sample) <= 60 for sample in col["samples"])
    assert all(len(item["value"]) <= 60 for item in col["top_values"])


def test_empty_and_unnamed_columns_are_flagged(tmp_path):
    profile = _profile(tmp_path, "a,b,\n1,,\n2,,\n")
    cols = _columns(profile)
    assert cols["b"]["kind"] == "empty"
    assert any("unnamed" in note.lower() for note in profile["warnings"])
    assert any("empty" in note.lower() for note in profile["warnings"])


def test_profile_is_json_safe(tmp_path):
    profile = _profile(tmp_path, "x,y\n1,\ninf,b\n3,c\n")
    json.dumps(profile, allow_nan=False)  # raises if NaN or Infinity leaked through


# ---------- limits and failures ----------
def test_row_and_column_limits(tmp_path):
    path = _csv(tmp_path, "a,b,c\n1,2,3\n4,5,6\n7,8,9\n10,11,12\n")
    assert _error_code(lambda: profile_file(path, "csv", ProfileLimits(3, 50, 10**7))) == "too_many_rows"
    assert _error_code(lambda: profile_file(path, "csv", ProfileLimits(100, 2, 10**7))) == "too_many_columns"


def test_row_limit_is_exact(tmp_path):
    path = _csv(tmp_path, "a\n1\n2\n3\n")
    assert profile_file(path, "csv", ProfileLimits(3, 50, 10**7))["row_count"] == 3


def test_empty_files_are_rejected(tmp_path):
    assert _error_code(lambda: profile_file(_csv(tmp_path, ""), "csv", LIMITS)) == "empty_dataset"
    assert _error_code(lambda: profile_file(_csv(tmp_path, "a,b\n"), "csv", LIMITS)) == "empty_dataset"


def test_rows_with_extra_fields_are_rejected(tmp_path):
    # pandas would silently shift these columns, so the profiler must reject the file instead
    assert _error_code(lambda: profile_file(_csv(tmp_path, "a,b\n1,2,3,4,5\n"), "csv", LIMITS)) == "ragged_rows"
    assert _error_code(lambda: profile_file(_csv(tmp_path, "a,b\n1,2\n3,4,\n"), "csv", LIMITS)) == "ragged_rows"


def test_ragged_error_names_the_line(tmp_path):
    with pytest.raises(ProfileError) as info:
        profile_file(_csv(tmp_path, "a,b\n1,2\n3,4,5\n"), "csv", LIMITS)
    assert "Line 3" in info.value.message


def test_consistent_trailing_delimiter_is_allowed(tmp_path):
    profile = _profile(tmp_path, "a,b,\n1,2,\n3,4,\n")
    assert profile["column_count"] == 3
    assert any("unnamed" in note.lower() for note in profile["warnings"])


def test_short_rows_are_padded_and_reported(tmp_path):
    profile = _profile(tmp_path, "a,b,c\n1,2,3\n4,5\n")
    assert _columns(profile)["c"]["missing"] == 1
    assert any("fewer fields" in note for note in profile["warnings"])

def test_unsupported_format(tmp_path):
    assert _error_code(lambda: profile_file(_csv(tmp_path, "a\n1\n"), "xls", LIMITS)) == "unsupported_format"


# ---------- Excel ----------
def _xlsx(tmp_path, frame, name="book.xlsx"):
    path = tmp_path / name
    frame.to_excel(path, index=False)
    return str(path)


def test_xlsx_profile(tmp_path):
    frame = pd.DataFrame(
        {
            "id": [1, 2, 3],
            "price": [1.5, 2.5, 3.5],
            "label": ["a", "b", "c"],
            "when": pd.date_range("2024-01-01", periods=3),
        }
    )
    profile = profile_file(_xlsx(tmp_path, frame), "xlsx", LIMITS)
    cols = _columns(profile)
    assert profile["format"] == "xlsx" and profile["row_count"] == 3
    assert profile["sheet_used"] == profile["sheets"][0]
    assert cols["id"]["kind"] == "integer" and cols["price"]["kind"] == "float"
    assert cols["label"]["kind"] == "text"
    assert cols["when"]["kind"] == "datetime" and cols["when"]["min"].startswith("2024-01-01")


def test_xlsx_that_is_not_a_zip(tmp_path):
    path = tmp_path / "book.xlsx"
    path.write_bytes(b"garbage")
    assert _error_code(lambda: profile_file(str(path), "xlsx", LIMITS)) == "parse_error"


def test_xlsx_uncompressed_cap(tmp_path):
    path = _xlsx(tmp_path, pd.DataFrame({"a": [1, 2]}))
    tiny = ProfileLimits(100, 50, 10)
    assert _error_code(lambda: profile_file(path, "xlsx", tiny)) == "file_too_large"


def test_xlsx_row_limit(tmp_path):
    path = _xlsx(tmp_path, pd.DataFrame({"a": range(10)}))
    assert _error_code(lambda: profile_file(path, "xlsx", ProfileLimits(5, 50, 10**7))) == "too_many_rows"


# ---------- planted truth ----------
def test_planted_facts_in_the_sample_dataset(tmp_path):
    path = write_sample(tmp_path / "sales.csv")
    profile = profile_file(str(path), "csv", ProfileLimits(5000, 50, 10**7))
    cols = _columns(profile)

    assert profile["row_count"] == 1020
    assert profile["duplicate_rows"] == 20
    assert cols["quantity"]["missing"] == 30 and cols["quantity"]["kind"] == "integer"
    assert cols["discount"]["missing"] == 50 and cols["discount"]["kind"] == "float"
    assert cols["region"]["whitespace_padded"] == 15 and cols["region"]["unique"] == 4
    assert cols["order_date"]["kind"] == "datetime"
    assert cols["order_date"]["min"].startswith("2024-01-01")
    assert cols["order_date"]["span_days"] == 364
    assert cols["unit_price"]["min"] == 5.0 and cols["unit_price"]["max"] == 500.0
    assert cols["order_id"]["unique"] == 1000 and cols["order_id"]["all_unique"] is False
    assert cols["status"]["unique"] == 3