"""Anthropic Messages API provider with SSE streaming."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx

from ..models import LlmStreamEvent, TokenUsage
from .base import LlmError, LlmProvider, build_fallback_usage

DEFAULT_ANTHROPIC_BASE = "https://api.anthropic.com/v1"


class AnthropicProvider(LlmProvider):
    """Calls POST {base_url}/messages with streaming enabled."""

    def __init__(
        self,
        model: str,
        api_key: str,
        base_url: str = DEFAULT_ANTHROPIC_BASE,
        timeout_seconds: int = 180,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(timeout_seconds=timeout_seconds, client=client)
        self.base_url = (base_url or DEFAULT_ANTHROPIC_BASE).rstrip("/")
        self.model = model
        self.api_key = api_key

    async def stream_complete(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.4,
        max_tokens: int = 1600,
    ) -> AsyncIterator[LlmStreamEvent]:
        if not self.api_key:
            raise LlmError("Anthropic API key is required.")

        url = f"{self.base_url}/messages"
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }

        client, should_close = await self._acquire_client()
        collected: list[str] = []
        p_toks = 0
        c_toks = 0
        got_usage = False
        try:
            async with client.stream(
                "POST",
                url,
                headers=headers,
                json=payload,
                timeout=httpx.Timeout(self.timeout_seconds, connect=15.0),
            ) as resp:
                if resp.status_code >= 400:
                    body = await resp.aread()
                    raise LlmError(f"Anthropic HTTP {resp.status_code}: {body.decode(errors='replace')[:300]}")
                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    try:
                        data = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
                    etype = data.get("type")
                    if etype == "message_start":
                        u = (data.get("message") or {}).get("usage") or {}
                        if "input_tokens" in u:
                            p_toks = int(u["input_tokens"])
                            got_usage = True
                    elif etype == "content_block_delta":
                        delta = (data.get("delta") or {}).get("text") or ""
                        if delta:
                            collected.append(delta)
                            yield LlmStreamEvent(delta=delta, done=False)
                    elif etype == "message_delta":
                        u = data.get("usage") or {}
                        if "output_tokens" in u:
                            c_toks = int(u["output_tokens"])
                            got_usage = True
        except httpx.ReadTimeout as exc:
            raise LlmError(f"Anthropic request timed out after {self.timeout_seconds}s: {exc}") from exc
        except httpx.HTTPError as exc:
            raise LlmError(f"Anthropic request error: {exc}") from exc
        finally:
            if should_close:
                await client.aclose()

        if got_usage:
            usage = TokenUsage(
                prompt_tokens=p_toks,
                completion_tokens=c_toks,
                total_tokens=p_toks + c_toks,
                is_estimated=False,
            )
        else:
            usage = build_fallback_usage(system_prompt, user_prompt, "".join(collected))
        yield LlmStreamEvent(delta="", done=True, usage=usage)
