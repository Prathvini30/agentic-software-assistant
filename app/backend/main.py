"""FastAPI entry point. Phase 1 only exposes a health check."""
from fastapi import FastAPI

from app.utils.config import get_settings

app = FastAPI(title="Agentic Software Assistant API", version="0.1.0")


@app.get("/health")
def health() -> dict:
    try:
        s = get_settings()
        return {
            "status": "ok",
            "provider": s.llm_provider,
            "model": s.model_name,
            "max_fix_attempts": s.max_fix_attempts,
        }
    except RuntimeError as exc:
        return {"status": "degraded", "detail": str(exc)}