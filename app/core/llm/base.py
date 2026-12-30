"""Base LLM provider abstraction, streaming contract, and token estimation."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator

import httpx

from ..models import LlmStreamEvent, TokenUsage


class LlmError(RuntimeError):
    """Normalized error raised by LLM providers."""


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def build_fallback_usage(system_prompt: str, user_prompt: str, output_text: str) -> TokenUsage:
    prompt_toks = estimate_tokens(system_prompt) + estimate_tokens(user_prompt)
    comp_toks = estimate_tokens(output_text)
    return TokenUsage(
        prompt_tokens=prompt_toks,
        completion_tokens=comp_toks,
        total_tokens=prompt_toks + comp_toks,
        is_estimated=True,
    )


class LlmProvider(ABC):
    """Abstract async LLM provider supporting both streaming and full completion."""

    def __init__(self, timeout_seconds: int = 180, client: httpx.AsyncClient | None = None) -> None:
        self.timeout_seconds = timeout_seconds
        self._client = client

    async def _acquire_client(self) -> tuple[httpx.AsyncClient, bool]:
        if self._client is not None:
            return self._client, False
        return httpx.AsyncClient(timeout=httpx.Timeout(self.timeout_seconds, connect=15.0)), True

    @abstractmethod
    async def stream_complete(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.4,
        max_tokens: int = 1600,
    ) -> AsyncIterator[LlmStreamEvent]:
        """Yield LlmStreamEvent chunks, ending with done=True and usage."""
        if False:  # pragma: no cover
            yield LlmStreamEvent()

    async def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.4,
        max_tokens: int = 1600,
    ) -> tuple[str, TokenUsage]:
        chunks: list[str] = []
        final_usage: TokenUsage | None = None
        async for ev in self.stream_complete(system_prompt, user_prompt, temperature, max_tokens):
            if ev.delta:
                chunks.append(ev.delta)
            if ev.done and ev.usage is not None:
                final_usage = ev.usage
        full_text = "".join(chunks)
        if final_usage is None:
            final_usage = build_fallback_usage(system_prompt, user_prompt, full_text)
        return full_text, final_usage
