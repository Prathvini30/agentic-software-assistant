"""Pydantic schemas for what the LLM agents must return.

The LLM is untrusted: everything it returns is validated here before use.
All fields are required (no defaults) because that works most reliably with
provider structured-output features.
"""
from typing import Literal

from pydantic import BaseModel, Field, field_validator

AgentName = Literal[
    "code_generation",
    "code_review",
    "test_generation",
    "testing",
    "debugging",
    "report",
]

MAX_PLANNED_FILES = 8


class RequirementSpec(BaseModel):
    project_title: str = Field(description="Short title for the project")
    summary: str = Field(description="One or two sentence summary of what to build")
    functional_requirements: list[str] = Field(
        description="What the software must do, one testable statement each"
    )
    non_functional_requirements: list[str] = Field(
        description="Quality needs: error handling, performance, readability, etc."
    )
    missing_or_ambiguous: list[str] = Field(
        description="Questions or gaps in the requirement. Empty list if none."
    )
    assumptions: list[str] = Field(
        description="Assumptions made to fill gaps. Empty list if none."
    )
    expected_behaviour: list[str] = Field(
        description="Concrete input -> output examples"
    )
    edge_cases: list[str] = Field(
        description="Boundary or error situations the code must handle"
    )

    @field_validator("project_title", "summary")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value.strip()

    @field_validator("functional_requirements")
    @classmethod
    def _needs_functional(cls, value: list[str]) -> list[str]:
        cleaned = [v.strip() for v in value if v.strip()]
        if not cleaned:
            raise ValueError("at least one functional requirement is required")
        return cleaned


class PlanTask(BaseModel):
    title: str = Field(description="Short task title")
    description: str = Field(description="What this task involves")
    assigned_agent: AgentName = Field(description="Which agent should do this task")


class DevelopmentPlan(BaseModel):
    planned_files: list[str] = Field(
        description="Source files to create, relative .py paths such as pan_validator.py. "
        "Do not include test files."
    )
    tasks: list[PlanTask] = Field(description="Ordered development tasks")
    notes: str = Field(description="Any short planning notes. Empty string if none.")

    @field_validator("planned_files")
    @classmethod
    def _safe_paths(cls, files: list[str]) -> list[str]:
        if not files:
            raise ValueError("at least one planned file is required")
        if len(files) > MAX_PLANNED_FILES:
            raise ValueError(f"at most {MAX_PLANNED_FILES} files are allowed")
        for path in files:
            if "\\" in path or ":" in path or path.startswith("/"):
                raise ValueError(f"unsafe file path: {path!r}")
            if any(part in ("", ".", "..") for part in path.split("/")):
                raise ValueError(f"unsafe file path: {path!r}")
            if not path.endswith(".py"):
                raise ValueError(f"only .py files are allowed: {path!r}")
        return files

    @field_validator("tasks")
    @classmethod
    def _needs_tasks(cls, tasks: list[PlanTask]) -> list[PlanTask]:
        if not tasks:
            raise ValueError("at least one task is required")
        return tasks