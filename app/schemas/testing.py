"""Schemas for generated pytest files (LLM output is validated here)."""
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.utils.paths import MAX_FILE_BYTES, safe_relative_path

MAX_TEST_FILES = 5
CATEGORIES = ("positive", "negative", "boundary")
_TEST_NAME = re.compile(r"test_[A-Za-z0-9_]+")


class GeneratedTestFile(BaseModel):
    path: str = Field(
        description="Test file at the project root, named test_<something>.py"
    )
    content: str = Field(description="Complete pytest file content")

    @field_validator("path")
    @classmethod
    def _check_path(cls, value: str) -> str:
        safe = safe_relative_path(value)
        if "/" in safe or not safe.startswith("test_"):
            raise ValueError(
                "test files must be at the project root and named test_<name>.py"
            )
        return safe

    @field_validator("content")
    @classmethod
    def _check_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("test file content must not be blank")
        if len(value.encode("utf-8")) > MAX_FILE_BYTES:
            raise ValueError(f"test file is larger than {MAX_FILE_BYTES} bytes")
        return value


class PlannedCase(BaseModel):
    name: str = Field(description="Exact name of the test function, e.g. test_valid_pan")
    category: Literal["positive", "negative", "boundary"] = Field(
        description="positive = normal valid use; negative = invalid input or an "
        "expected error; boundary = edge values and limits"
    )
    file: str = Field(description="Test file that contains this function")
    description: str = Field(description="One line: what behaviour this test checks")

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        if not _TEST_NAME.fullmatch(value):
            raise ValueError("test names must look like test_something")
        return value


class GeneratedTests(BaseModel):
    files: list[GeneratedTestFile] = Field(description="Complete pytest files")
    cases: list[PlannedCase] = Field(
        description="One entry for EVERY test function defined in the files. "
        "A parametrized test is listed once."
    )

    @model_validator(mode="after")
    def _check_consistency(self) -> "GeneratedTests":
        if not self.files:
            raise ValueError("at least one test file is required")
        if len(self.files) > MAX_TEST_FILES:
            raise ValueError(f"at most {MAX_TEST_FILES} test files are allowed")
        paths = [f.path for f in self.files]
        if len(paths) != len(set(paths)):
            raise ValueError("duplicate test file paths")
        if not self.cases:
            raise ValueError("at least one test case is required")

        keys = [(c.file, c.name) for c in self.cases]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate test cases")
        for case in self.cases:
            if case.file not in paths:
                raise ValueError(f"case {case.name} refers to unknown file {case.file}")

        present = {c.category for c in self.cases}
        missing = [c for c in CATEGORIES if c not in present]
        if missing:
            raise ValueError(f"missing test categories: {', '.join(missing)}")
        return self