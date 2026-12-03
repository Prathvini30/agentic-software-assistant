"""Schemas for generated code and code reviews (LLM output is validated here)."""
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.utils.paths import MAX_FILE_BYTES, MAX_FILES, safe_relative_path


class CodeFile(BaseModel):
    path: str = Field(description="Relative .py path using forward slashes")
    content: str = Field(description="Complete file content")

    @field_validator("path")
    @classmethod
    def _check_path(cls, value: str) -> str:
        return safe_relative_path(value)

    @field_validator("content")
    @classmethod
    def _check_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("file content must not be blank")
        if len(value.encode("utf-8")) > MAX_FILE_BYTES:
            raise ValueError(f"file is larger than {MAX_FILE_BYTES} bytes")
        return value


class GeneratedCode(BaseModel):
    files: list[CodeFile] = Field(description="All files, each with its complete content")
    notes: str = Field(description="Short notes about the implementation. Empty string if none.")

    @model_validator(mode="after")
    def _check_files(self) -> "GeneratedCode":
        if not self.files:
            raise ValueError("at least one file is required")
        if len(self.files) > MAX_FILES:
            raise ValueError(f"at most {MAX_FILES} files are allowed")
        paths = [f.path for f in self.files]
        if len(paths) != len(set(paths)):
            raise ValueError("duplicate file paths")
        return self


class ReviewIssue(BaseModel):
    severity: Literal["high", "medium", "low"] = Field(
        description="high = wrong behaviour, crash or unsafe; "
        "medium = a required case is not handled; low = style only"
    )
    file: str = Field(description="File the issue is in, or - if general")
    description: str = Field(description="What is wrong")
    suggestion: str = Field(description="How to fix it")


class CodeReview(BaseModel):
    passed: bool = Field(description="True unless there is a high or medium issue")
    summary: str = Field(description="One or two sentence verdict")
    issues: list[ReviewIssue] = Field(description="All issues found. Empty list if none.")