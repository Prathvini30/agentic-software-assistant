"""Single place where the LLM client is created.

Every agent calls get_llm(). Switching provider (Claude / Gemini / Ollama)
is a one-line change in .env, and no agent code needs to change.
"""
from app.utils.config import get_settings


def get_llm(max_tokens: int = 4096):
    s = get_settings()

    if s.llm_provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(
            model=s.claude_model,
            api_key=s.anthropic_api_key.get_secret_value(),
            max_tokens=max_tokens,
            timeout=s.llm_timeout_seconds,
            max_retries=s.llm_max_retries,
        )

    if s.llm_provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=s.gemini_model,
            google_api_key=s.google_api_key.get_secret_value(),
            max_output_tokens=max_tokens,
            timeout=s.llm_timeout_seconds,
            max_retries=s.llm_max_retries,
        )

    from langchain_ollama import ChatOllama  # needs: pip install langchain-ollama

    return ChatOllama(
        model=s.ollama_model,
        base_url=s.ollama_base_url,
        num_predict=max_tokens,
        client_kwargs={"timeout": s.llm_timeout_seconds},
    )