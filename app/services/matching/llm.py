"""Thin OpenAI-compatible LLM clients with ILMU primary and DeepSeek fallback."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any, ClassVar, Protocol

from openai import AsyncOpenAI

from app.shared.config import Settings


class LLMUnavailable(RuntimeError):
    """Raised when an LLM provider is disabled or missing credentials."""


class OpenAIChatClient:
    """Shared async chat completion client for OpenAI-compatible APIs."""

    provider_name: str = "llm"
    min_max_tokens: ClassVar[int] = 0
    default_completion_kwargs: ClassVar[dict[str, Any]] = {}

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout: float,
    ) -> None:
        self.model = model
        self.timeout = timeout
        self.client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout,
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
            "max_tokens": max(max_tokens, self.min_max_tokens),
            **self.default_completion_kwargs,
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


class ILMUClient(OpenAIChatClient):
    """Primary ILMU chat completion client."""

    provider_name = "ilmu"
    min_max_tokens: ClassVar[int] = 1600
    default_completion_kwargs: ClassVar[dict[str, Any]] = {"reasoning_effort": "low"}

    def __init__(self, settings: Settings, timeout: float | None = None) -> None:
        if not settings.match_agent_enabled or not settings.ilmu_api_key.strip():
            raise LLMUnavailable("ILMU is disabled or ILMU_API_KEY is empty")
        super().__init__(
            api_key=settings.ilmu_api_key,
            base_url=settings.ilmu_base_url,
            model=settings.ilmu_model,
            timeout=timeout if timeout is not None else settings.match_timeout_seconds,
        )


class DeepSeekClient(OpenAIChatClient):
    """Fallback DeepSeek chat completion client."""

    provider_name = "deepseek"

    def __init__(self, settings: Settings, timeout: float | None = None) -> None:
        if not settings.match_agent_enabled or not settings.deepseek_api_key.strip():
            raise LLMUnavailable("DeepSeek is disabled or DEEPSEEK_API_KEY is empty")
        super().__init__(
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
            model=settings.deepseek_model,
            timeout=timeout if timeout is not None else settings.match_timeout_seconds,
        )


def empty_usage() -> dict[str, int]:
    """Return a zeroed token usage dict."""
    return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


_SECRET_TOKEN_RE = re.compile(
    r"(?:sk|re|pk|rk|whsec|gh[pousr])_[A-Za-z0-9_-]{6,}|sk-[A-Za-z0-9_-]{6,}"
)


def format_llm_error(exc: Exception) -> str:
    """Format an LLM provider exception without exposing API key fragments."""
    sanitized = _SECRET_TOKEN_RE.sub("[REDACTED]", str(exc))
    return f"llm_error: {type(exc).__name__}: {sanitized[:200]}"


def add_usage(totals: dict[str, int], usage: dict[str, int]) -> None:
    """Accumulate token counts in place."""
    for key in totals:
        totals[key] += usage.get(key, 0)


def usage_of(response: Any) -> dict[str, int]:
    """Return token usage from an OpenAI-style response."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return empty_usage()
    return {
        "prompt_tokens": int(getattr(usage, "prompt_tokens", 0) or 0),
        "completion_tokens": int(getattr(usage, "completion_tokens", 0) or 0),
        "total_tokens": int(getattr(usage, "total_tokens", 0) or 0),
    }


def configured_client_types(settings: Settings) -> list[type[ILMUClient | DeepSeekClient]]:
    """Return enabled LLM client classes in priority order (ILMU first, DeepSeek fallback)."""
    if not settings.match_agent_enabled:
        return []
    client_types: list[type[ILMUClient | DeepSeekClient]] = []
    if settings.ilmu_api_key.strip():
        client_types.append(ILMUClient)
    if settings.deepseek_api_key.strip():
        client_types.append(DeepSeekClient)
    return client_types


class ToolRunner(Protocol):
    """Protocol for domain tool dispatchers used in the LLM loop."""

    def run(self, name: str, arguments: dict[str, Any]) -> Any: ...


def _json_dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


async def run_tool_loop[T](
    *,
    client: OpenAIChatClient,
    messages: list[dict[str, Any]],
    tools: ToolRunner,
    tool_specs: list[dict[str, Any]],
    max_tool_calls: int,
    max_tokens: int,
    parse_fn: Callable[[str], tuple[T | None, str | None]],
    repair_suffix: str,
) -> tuple[T | None, dict[str, int], str | None]:
    """Execute one OpenAI tool-calling loop with single JSON repair on schema failure."""
    totals = empty_usage()
    tool_calls = 0
    try:
        async with asyncio.timeout(client.timeout):
            while True:
                response = await client.complete(
                    messages,
                    tools=tool_specs,
                    max_tokens=max_tokens,
                )
                add_usage(totals, usage_of(response))
                message = response.choices[0].message
                if message.tool_calls and tool_calls < max_tool_calls:
                    messages.append(
                        {
                            "role": "assistant",
                            "content": message.content,
                            "tool_calls": [
                                {
                                    "id": call.id,
                                    "type": "function",
                                    "function": {
                                        "name": call.function.name,
                                        "arguments": call.function.arguments,
                                    },
                                }
                                for call in message.tool_calls
                            ],
                        }
                    )
                    for call in message.tool_calls:
                        if tool_calls >= max_tool_calls:
                            messages.append(
                                {
                                    "role": "tool",
                                    "tool_call_id": call.id,
                                    "content": _json_dumps(
                                        {"error": "Tool budget exhausted."}
                                    ),
                                }
                            )
                            continue
                        tool_calls += 1
                        try:
                            arguments = json.loads(call.function.arguments or "{}")
                            if not isinstance(arguments, dict):
                                arguments = {}
                        except json.JSONDecodeError:
                            arguments = {}
                        result = tools.run(call.function.name, arguments)
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call.id,
                                "content": _json_dumps(result),
                            }
                        )
                    if tool_calls >= max_tool_calls:
                        messages.append(
                            {
                                "role": "user",
                                "content": "Tool budget exhausted. Return the final JSON now.",
                            }
                        )
                    continue

                content = message.content or ""
                parsed, parse_error = parse_fn(content)
                if parsed is not None:
                    return parsed, totals, None

                repair_response = await client.complete(
                    [
                        *messages,
                        {"role": "assistant", "content": content[:4000]},
                        {
                            "role": "user",
                            "content": (
                                f"That output failed validation: {parse_error}. "
                                f"{repair_suffix}"
                            ),
                        },
                    ],
                    response_format={"type": "json_object"},
                    max_tokens=max_tokens,
                )
                add_usage(totals, usage_of(repair_response))
                repaired, _ = parse_fn(repair_response.choices[0].message.content or "")
                if repaired is not None:
                    return repaired, totals, None
                return None, totals, f"schema_invalid: {parse_error}"
    except TimeoutError:
        return None, totals, "timeout"
    except Exception as exc:
        return None, totals, format_llm_error(exc)


async def call_with_fallback[T](
    settings: Settings,
    timeout: int,
    runner: Callable[
        [OpenAIChatClient], Awaitable[tuple[T | None, dict[str, int], str | None]]
    ],
    log: logging.Logger,
) -> tuple[T | None, dict[str, int], str | None]:
    """Execute runner against ILMU first, falling back to DeepSeek within timeout."""
    client_types = configured_client_types(settings)
    if not client_types:
        return None, empty_usage(), "agent_disabled_or_missing_key"

    totals = empty_usage()
    last_reason: str | None = None
    deadline = time.monotonic() + timeout
    for index, client_cls in enumerate(client_types):
        remaining = deadline - time.monotonic()
        if index > 0 and remaining <= 0.1:
            break
        attempt_timeout = (
            max(1.0, min(remaining, timeout * 0.6))
            if index == 0 and len(client_types) > 1
            else max(1.0, remaining)
        )
        client = client_cls(settings, timeout=attempt_timeout)
        try:
            output, usage, reason = await runner(client)
        finally:
            await client.close()
        add_usage(totals, usage)
        if output is not None:
            return output, totals, None
        last_reason = reason
        if index + 1 < len(client_types):
            log.warning(
                "LLM provider %s failed (%s); falling back to %s",
                client.provider_name,
                reason or "unknown",
                client_types[index + 1].provider_name,
            )
    return None, totals, last_reason
