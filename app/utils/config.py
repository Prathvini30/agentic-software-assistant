"""Central, validated application configuration.

Supports multiple LLM providers. Secrets come from environment variables
(loaded from .env) and are stored as SecretStr so they are masked in logs.
"""
import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field, SecretStr

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env")

Provider = Literal["anthropic", "gemini", "ollama"]


class Settings(BaseModel):
    llm_provider: Provider = "anthropic"
    anthropic_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None
    claude_model: str = "claude-sonnet-5-5"
    gemini_model: str = "gemini-3.5-flash-lite"
    ollama_model: str = "qwen2.5-coder:7b"
    ollama_base_url: str = "http://localhost:11434"
    llm_timeout_seconds: int = Field(default=60, gt=0, le=600)
    llm_max_retries: int = Field(default=2, ge=0, le=5)
    max_fix_attempts: int = Field(default=3, ge=1, le=10)
    database_url: str = "sqlite:///./agentic_assistant.db"
    workspace_dir: Path = BASE_DIR / "workspace"
    reports_dir: Path = BASE_DIR / "reports"

    @property
    def model_name(self) -> str:
        return {
            "anthropic": self.claude_model,
            "gemini": self.gemini_model,
            "ollama": self.ollama_model,
        }[self.llm_provider]


def _secret(name: str) -> SecretStr | None:
    value = os.getenv(name, "").strip()
    if not value or value.startswith(("your-", "paste-")):
        return None
    return SecretStr(value)


@lru_cache
def get_settings() -> Settings:
    """Build settings once. Fails loudly if the chosen provider is misconfigured."""
    provider = os.getenv("LLM_PROVIDER", "anthropic").strip().lower()
    if provider not in ("anthropic", "gemini", "ollama"):
        raise RuntimeError(
            f"LLM_PROVIDER '{provider}' is not supported. Use anthropic, gemini or ollama."
        )

    anthropic_key = _secret("ANTHROPIC_API_KEY")
    google_key = _secret("GOOGLE_API_KEY")

    if provider == "anthropic" and anthropic_key is None:
        raise RuntimeError("ANTHROPIC_API_KEY is missing. Add it to .env.")
    if provider == "gemini" and google_key is None:
        raise RuntimeError("GOOGLE_API_KEY is missing. Add it to .env.")

    return Settings(
        llm_provider=provider,
        anthropic_api_key=anthropic_key,
        google_api_key=google_key,
        claude_model=os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5"),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        ollama_model=os.getenv("OLLAMA_MODEL", "qwen2.5-coder:7b"),
        ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        llm_timeout_seconds=int(os.getenv("LLM_TIMEOUT_SECONDS", "60")),
        llm_max_retries=int(os.getenv("LLM_MAX_RETRIES", "2")),
        max_fix_attempts=int(os.getenv("MAX_FIX_ATTEMPTS", "3")),
        database_url=os.getenv("DATABASE_URL", "sqlite:///./agentic_assistant.db"),
    )