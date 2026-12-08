"""Shared pytest setup."""
import pytest

from app.agents import base

from app.database import db
from app.utils import config


@pytest.fixture(autouse=True)
def block_real_llm_calls(monkeypatch):
    """No test may call the real LLM. Tests must patch invoke_structured or base.get_llm."""

    def blocked(*args, **kwargs):
        # pytest.fail raises a BaseException, so agent error handling cannot swallow it.
        pytest.fail(
            "A test tried to call the real LLM. Patch invoke_structured or base.get_llm.",
            pytrace=False,
        )

    monkeypatch.setattr(base, "get_llm", blocked)



def _clear_caches() -> None:
    config.get_settings.cache_clear()
    db.get_engine.cache_clear()
    db.get_sessionmaker.cache_clear()


@pytest.fixture(autouse=True)
def hermetic_settings(monkeypatch):
    """Tests must never depend on a developer's .env file or real database."""
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key-not-real")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    for name in (
        "ANTHROPIC_API_KEY", "MAX_FIX_ATTEMPTS", "LLM_MAX_RETRIES", "LLM_TIMEOUT_SECONDS",
        "MAX_UPLOAD_MB", "MAX_DATASET_ROWS", "MAX_DATASET_COLUMNS",
        "MAX_XLSX_UNCOMPRESSED_MB", "PROFILE_TIMEOUT_SECONDS", "PROFILE_MEMORY_MB", "UPLOADS_DIR","ANALYSIS_TIMEOUT_SECONDS", "ANALYSIS_MEMORY_MB",
    ):
        monkeypatch.delenv(name, raising=False)
    _clear_caches()
    yield
    _clear_caches()