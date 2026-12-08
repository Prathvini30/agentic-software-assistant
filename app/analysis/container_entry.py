"""Entry point inside the analysis container. Prints ONE nonce-marked result line."""
import json
import os

# Remove the nonce from the environment before any other code runs.
NONCE = os.environ.pop("SANDBOX_NONCE", "")

from profiler import ProfileError, ProfileLimits, profile_file  # noqa: E402


def _short(text, limit=300):
    text = str(text)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def run() -> dict:
    try:
        file_format = os.environ["DATASET_FORMAT"]
        if file_format not in ("csv", "xlsx"):
            raise ProfileError("unsupported_format", "Unsupported format.")
        limits = ProfileLimits(
            max_rows=int(os.environ["MAX_ROWS"]),
            max_columns=int(os.environ["MAX_COLS"]),
            max_xlsx_uncompressed_bytes=int(os.environ["MAX_XLSX_BYTES"]),
        )
        profile = profile_file(f"/data/data.{file_format}", file_format, limits)
        return {"ok": True, "profile": profile}
    except ProfileError as exc:
        return {"ok": False, "code": exc.code, "error": exc.message}
    except Exception as exc:  # noqa: BLE001 - always report something
        return {"ok": False, "code": "internal_error", "error": _short(repr(exc))}


def main() -> None:
    result = run()
    try:
        line = json.dumps(result, allow_nan=False, separators=(",", ":"))
    except (ValueError, TypeError) as exc:
        line = json.dumps(
            {"ok": False, "code": "internal_error", "error": _short(repr(exc))},
            separators=(",", ":"),
        )
    print("\n@@RESULT:" + NONCE + "@@" + line + "@@END@@", flush=True)


main()