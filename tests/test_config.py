import pytest

from app.utils import config


@pytest.fixture(autouse=True)
def clear_cache():
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()


def test_anthropic_missing_key_raises(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        config.get_settings()


def test_gemini_missing_key_raises(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        config.get_settings()


def test_unknown_provider_raises(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "nonsense")
    with pytest.raises(RuntimeError):
        config.get_settings()


def test_valid_key_loads_and_is_masked(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key-123")
    s = config.get_settings()
    assert s.max_fix_attempts >= 1
    assert "test-google-key-123" not in repr(s)