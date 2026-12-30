"""Google Gemini REST API provider with SSE streaming."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx

from ..models import LlmStreamEvent, TokenUsage
from .base import LlmError, LlmProvider, build_fallback_usage

DEFAULT_GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"


class GeminiProvider(LlmProvider):
    """Calls Gemini streamGenerateContent?alt=sse."""

    def __init__(
        self,
        model: str,
        api_key: str,
        base_url: str = DEFAULT_GEMINI_BASE,
        timeout_seconds: int = 180,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(timeout_seconds=timeout_seconds, client=client)
        self.base_url = (base_url or DEFAULT_GEMINI_BASE).rstrip("/")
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
            raise LlmError("Gemini API key is required.")

        url = f"{self.base_url}/models/{self.model}:streamGenerateContent"
        params = {"alt": "sse", "key": self.api_key}
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            },
        }

        client, should_close = await self._acquire_client()
        collected: list[str] = []
        usage: TokenUsage | None = None
        try:
            async with client.stream(
                "POST",
                url,
                params=params,
                json=payload,
                timeout=httpx.Timeout(self.timeout_seconds, connect=15.0),
            ) as resp:
                if resp.status_code >= 400:
                    body = await resp.aread()
                    raise LlmError(f"Gemini HTTP {resp.status_code}: {body.decode(errors='replace')[:300]}")
                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    try:
                        data = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue

                    candidates = data.get("candidates") or []
                    if candidates:
                        parts = (candidates[0].get("content") or {}).get("parts") or []
                        for part in parts:
                            text = part.get("text") or ""
                            if text:
                                collected.append(text)
                                yield LlmStreamEvent(delta=text, done=False)

                    meta = data.get("usageMetadata")
                    if isinstance(meta, dict):
                        p = int(meta.get("promptTokenCount", 0))
                        c = int(meta.get("candidatesTokenCount", 0))
                        t = int(meta.get("totalTokenCount", p + c))
                        usage = TokenUsage(prompt_tokens=p, completion_tokens=c, total_tokens=t, is_estimated=False)
        except httpx.ReadTimeout as exc:
            raise LlmError(f"Gemini request timed out after {self.timeout_seconds}s: {exc}") from exc
        except httpx.HTTPError as exc:
            raise LlmError(f"Gemini request error: {exc}") from exc
        finally:
            if should_close:
                await client.aclose()

        if usage is None:
            usage = build_fallback_usage(system_prompt, user_prompt, "".join(collected))
        yield LlmStreamEvent(delta="", done=True, usage=usage)
