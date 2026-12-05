"""The shared state that flows through the LangGraph workflow.

Every agent receives this dictionary and returns only the keys it changes.
Keys marked with operator.add are APPENDED to instead of overwritten.
"""
import operator
from typing import Annotated

from typing_extensions import TypedDict


class WorkflowState(TypedDict, total=False):
    # --- inputs (set once by the runner) ---
    project_id: int
    project_name: str
    requirement_text: str
    language: str
    max_attempts: int  # limit for review rounds AND fix attempts
    sim: dict  # simulation switches, used only by the fake agents
    execution_approved: bool  # explicit human approval to run code in the sandbox

    # --- requirement analysis / planning ---
    spec: dict
    plan: dict
    tasks: list[str]

    # --- code generation and review ---
    files: dict[str, str]  # path -> content
    workspace_path: str  # set only when real files were written to disk
    code_generations: int
    review_passed: bool
    review_issues: list[str]
    review_summary: str
    review_rounds: int

    # --- tests ---
    test_files: dict[str, str]
    test_cases: list[dict]
    tests_written: bool  # True only when a real agent wrote test files to disk
    test_result: dict  # latest run: total, passed, failed, errors, ...
    test_history: Annotated[list[dict], operator.add]  # every run, appended

    # --- debugging ---
    fix_attempts: int

    # --- outcome ---
    report: str
    status: str  # "completed" or "failed" (decided by code, not by an LLM)
    error: str
    log: Annotated[list[str], operator.add]