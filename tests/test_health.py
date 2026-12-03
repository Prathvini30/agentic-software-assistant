from fastapi.testclient import TestClient

from app.backend.main import app
from app.utils import config

client = TestClient(app)


def test_health_ok_with_key(monkeypatch):
    config.get_settings.cache_clear()
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key-123")
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["provider"] == "gemini"
    assert "test-google-key" not in str(body)
    config.get_settings.cache_clear()


def test_health_degraded_without_key(monkeypatch):
    config.get_settings.cache_clear()
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    assert client.get("/health").json()["status"] == "degraded"
    config.get_settings.cache_clear()