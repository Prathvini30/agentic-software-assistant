"""Schema for the result of an analysis run. The result comes out of a sandbox that ran
untrusted code, so every size and type is validated before the host uses it."""
import base64
import math
from typing import Literal

from pydantic import (
    BaseModel,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from app.analysis import policy

LABEL_PATTERN = r"^[A-Za-z][A-Za-z0-9_ .\-]{0,99}$"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
Scalar = StrictBool | StrictInt | StrictFloat | StrictStr | None


def _check_scalar(value):
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("numbers must be finite")
    if isinstance(value, str) and len(value) > policy.MAX_STRING_CHARS:
        raise ValueError("text value is too long")
    return value


class ValueItem(BaseModel):
    label: str = Field(pattern=LABEL_PATTERN)
    value: Scalar

    @field_validator("value")
    @classmethod
    def _value(cls, value):
        return _check_scalar(value)


class TableItem(BaseModel):
    label: str = Field(pattern=LABEL_PATTERN)
    columns: list[str] = Field(min_length=1, max_length=policy.MAX_TABLE_COLS)
    rows: list[list[Scalar]] = Field(max_length=policy.MAX_TABLE_ROWS)
    row_count: int = Field(ge=0)

    @model_validator(mode="after")
    def _shape(self) -> "TableItem":
        for row in self.rows:
            if len(row) != len(self.columns):
                raise ValueError("every row must have one cell per column")
            for cell in row:
                _check_scalar(cell)
        if self.row_count != len(self.rows):
            raise ValueError("row_count does not match the rows")
        return self


class ChartItem(BaseModel):
    label: str = Field(pattern=LABEL_PATTERN)
    png_base64: str

    @field_validator("png_base64")
    @classmethod
    def _png(cls, value: str) -> str:
        raw = base64.b64decode(value, validate=True)
        if not raw.startswith(PNG_MAGIC):
            raise ValueError("chart is not a PNG image")
        if len(raw) > policy.MAX_CHART_BYTES:
            raise ValueError("chart image is too large")
        return value


class RunError(BaseModel):
    type: str = Field(max_length=100)
    message: str = Field(max_length=500)
    lines: list[str] = Field(max_length=10)


class AnalysisRun(BaseModel):
    status: Literal["succeeded", "code_error", "crashed", "timeout"]
    error: RunError | None = None
    values: list[ValueItem] = Field(max_length=policy.MAX_VALUES)
    tables: list[TableItem] = Field(max_length=policy.MAX_TABLES)
    charts: list[ChartItem] = Field(max_length=policy.MAX_CHARTS)
    stdout: str = Field(max_length=policy.MAX_STREAM_CHARS + 200)
    stderr: str = Field(max_length=policy.MAX_STREAM_CHARS + 200)
    stdout_truncated: bool
    duration_seconds: float = Field(ge=0)

    @model_validator(mode="after")
    def _consistent(self) -> "AnalysisRun":
        labels = (
            [v.label for v in self.values]
            + [t.label for t in self.tables]
            + [c.label for c in self.charts]
        )
        if len(labels) != len(set(labels)):
            raise ValueError("labels must be unique across all results")
        if self.status == "succeeded" and self.error is not None:
            raise ValueError("a succeeded run cannot carry an error")
        return self