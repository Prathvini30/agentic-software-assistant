from app.utils.config import get_settings


def test_settings_ignore_the_local_env_file():
    settings = get_settings()
    assert settings.llm_provider == "gemini"
    assert settings.google_api_key.get_secret_value() == "test-key-not-real"
    assert settings.database_url == "sqlite:///:memory:"