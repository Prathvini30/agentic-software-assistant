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

    # --- datasets (Data Analyst) ---
    uploads_dir: Path = BASE_DIR / "uploads"
    max_upload_mb: int = Field(default=25, gt=0, le=200)
    max_dataset_rows: int = Field(default=200_000, gt=0, le=5_000_000)
    max_dataset_columns: int = Field(default=200, gt=0, le=2000)
    max_xlsx_uncompressed_mb: int = Field(default=50, gt=0, le=500)
    profile_timeout_seconds: int = Field(default=90, gt=0, le=600)
    profile_memory_mb: int = Field(default=768, ge=128, le=4096)
    analysis_timeout_seconds: int = Field(default=60, ge=15, le=600)
    analysis_memory_mb: int = Field(default=512, ge=128, le=4096)

    @property
    def model_name(self) -> str:
        return {
            "anthropic": self.claude_model,
            "gemini": self.gemini_model,
            "ollama": self.ollama_model,
        }[self.llm_provider]

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def max_xlsx_uncompressed_bytes(self) -> int:
        return self.max_xlsx_uncompressed_mb * 1024 * 1024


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
        uploads_dir=Path(os.getenv("UPLOADS_DIR", str(BASE_DIR / "uploads"))),
        max_upload_mb=int(os.getenv("MAX_UPLOAD_MB", "25")),
        max_dataset_rows=int(os.getenv("MAX_DATASET_ROWS", "200000")),
        max_dataset_columns=int(os.getenv("MAX_DATASET_COLUMNS", "200")),
        max_xlsx_uncompressed_mb=int(os.getenv("MAX_XLSX_UNCOMPRESSED_MB", "50")),
        profile_timeout_seconds=int(os.getenv("PROFILE_TIMEOUT_SECONDS", "90")),
        profile_memory_mb=int(os.getenv("PROFILE_MEMORY_MB", "768")),
        analysis_timeout_seconds=int(os.getenv("ANALYSIS_TIMEOUT_SECONDS", "60")),
        analysis_memory_mb=int(os.getenv("ANALYSIS_MEMORY_MB", "512")),
    )