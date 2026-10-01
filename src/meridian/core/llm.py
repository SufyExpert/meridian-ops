"""Thin OpenAI wrapper. The key comes only from settings (.env)."""
from openai import AsyncOpenAI

from meridian.core.config import get_settings
from meridian.core.errors import LLMUnavailableError
from meridian.core.logger import get_logger

log = get_logger(__name__)
_client: AsyncOpenAI | None = None


def _get_client() -> AsyncOpenAI:
    global _client
    s = get_settings()
    if not s.has_openai:
        raise LLMUnavailableError("OPENAI_API_KEY is not configured")
    if _client is None:
        _client = AsyncOpenAI(api_key=s.openai_key, timeout=s.openai_timeout_seconds, max_retries=2)
    return _client


async def complete(system: str, user: str, max_tokens: int = 600) -> str:
    """One chat completion. Model-agnostic: no temperature, uses max_completion_tokens."""
    s = get_settings()
    resp = await _get_client().chat.completions.create(
        model=s.openai_model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_completion_tokens=max_tokens,
    )
    return (resp.choices[0].message.content or "").strip()
