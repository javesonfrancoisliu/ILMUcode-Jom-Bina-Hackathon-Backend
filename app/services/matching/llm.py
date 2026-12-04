"""Thin DeepSeek client (OpenAI-compatible API)."""

from __future__ import annotations

from typing import Any

from openai import AsyncOpenAI

from app.shared.config import Settings


class LLMUnavailable(RuntimeError):
    """L l m unavailable class."""
    pass


class DeepSeekClient:
    """Deep seek client class."""
    def __init__(self, settings: Settings) -> None:
        """Create the DeepSeek client from settings."""
        if not settings.llm_enabled:
            raise LLMUnavailable("DeepSeek is disabled or DEEPSEEK_API_KEY is empty")
        self.model = settings.deepseek_model
        self.timeout = settings.match_timeout_seconds
        self.client = AsyncOpenAI(
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
            timeout=settings.match_timeout_seconds,
            max_retries=0,
        )

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, str] | None = None,
        max_tokens: int = 1400,
    ) -> Any:
        """Send one chat completion request."""
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if response_format:
            kwargs["response_format"] = response_format
        return await self.client.chat.completions.create(**kwargs)

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self.client.close()


def usage_of(response: Any) -> dict[str, int]:
    """Return token usage from an OpenAI-style response."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    return {
        "prompt_tokens": int(getattr(usage, "prompt_tokens", 0) or 0),
        "completion_tokens": int(getattr(usage, "completion_tokens", 0) or 0),
        "total_tokens": int(getattr(usage, "total_tokens", 0) or 0),
    }
