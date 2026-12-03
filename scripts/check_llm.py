"""Manual connectivity check. Run: python -m scripts.check_llm"""
from app.utils.config import get_settings
from app.utils.llm import get_llm


def main() -> None:
    s = get_settings()
    print(f"Provider: {s.llm_provider}")
    print(f"Model: {s.model_name}")

    reply = get_llm(max_tokens=50).invoke("Reply with exactly: CONNECTION_OK")
    content = reply.content
    if isinstance(content, list):
        content = "".join(
            b.get("text", "") if isinstance(b, dict) else str(b) for b in content
        )
    print(f"Model says: {content}")


if __name__ == "__main__":
    main()