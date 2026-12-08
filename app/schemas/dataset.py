"""Schema for dataset profiles. The profile comes from our own code, but it is derived
from untrusted data, so its shape and sizes are validated before it is stored."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_COLUMNS = 2000


class ColumnProfile(BaseModel):
    model_config = ConfigDict(extra="allow")  # kind-specific statistics are extra fields

    position: int = Field(ge=0)
    name: str
    kind: Literal["integer", "float", "boolean", "datetime", "text", "empty"]
    count: int = Field(ge=0)
    missing: int = Field(ge=0)
    missing_pct: float = Field(ge=0, le=100)
    unique: int = Field(ge=0)
    unique_pct: float = Field(ge=0, le=100)
    constant: bool
    all_unique: bool
    samples: list[str] = Field(max_length=10)


class DatasetProfile(BaseModel):
    format: Literal["csv", "xlsx"]
    encoding: str | None = None
    delimiter: str | None = None
    sheet_used: str | None = None
    sheets: list[str] = Field(max_length=50)
    row_count: int = Field(ge=1)
    column_count: int = Field(ge=1, le=MAX_COLUMNS)
    duplicate_rows: int | None = Field(default=None, ge=0)
    columns: list[ColumnProfile]
    warnings: list[str] = Field(max_length=50)

    @model_validator(mode="after")
    def _consistent(self) -> "DatasetProfile":
        if len(self.columns) != self.column_count:
            raise ValueError("column_count does not match the number of columns")
        for index, column in enumerate(self.columns):
            if column.position != index:
                raise ValueError("column positions must be sequential")
            if column.count + column.missing != self.row_count:
                raise ValueError(f"count + missing does not equal row_count for column {column.name!r}")
        return self