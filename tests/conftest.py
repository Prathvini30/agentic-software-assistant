"""Shared pytest setup."""
import pytest

from app.agents import base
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

@pytest.fixture(autouse=True)
def hermetic_settings(monkeypatch):
    """Tests must never depend on a developer's local .env file."""
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key-not-real")
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()