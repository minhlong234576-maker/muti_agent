"""OpenAI-compatible LLM provider (OpenAI, OpenRouter, Ollama, LM Studio, Custom)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx

from ..models import LlmStreamEvent, TokenUsage
from .base import LlmError, LlmProvider, build_fallback_usage


class OpenAICompatProvider(LlmProvider):
    """Calls POST {base_url}/chat/completions with SSE streaming and usage tracking."""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout_seconds: int = 180,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(timeout_seconds=timeout_seconds, client=client)
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key or ""

    async def stream_complete(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.4,
        max_tokens: int = 1600,
    ) -> AsyncIterator[LlmStreamEvent]:
        url = f"{self.base_url}/chat/completions"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        payload: dict = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }

        client, should_close = await self._acquire_client()
        collected: list[str] = []
        usage: TokenUsage | None = None
        try:
            async with client.stream(
                "POST",
                url,
                headers=headers,
                json=payload,
                timeout=httpx.Timeout(self.timeout_seconds, connect=15.0),
            ) as resp:
                # Some local servers reject stream_options; retry once without it.
                if resp.status_code == 400 and "stream_options" in payload:
                    await resp.aread()
                    payload.pop("stream_options", None)
                    async with client.stream(
                        "POST",
                        url,
                        headers=headers,
                        json=payload,
                        timeout=httpx.Timeout(self.timeout_seconds, connect=15.0),
                    ) as retry_resp:
                        if retry_resp.status_code >= 400:
                            body = await retry_resp.aread()
                            raise LlmError(f"HTTP {retry_resp.status_code}: {body.decode(errors='replace')[:300]}")
                        async for ev in self._parse_sse(retry_resp, collected):
                            if ev.usage is not None:
                                usage = ev.usage
                            if ev.delta:
                                yield ev
                elif resp.status_code >= 400:
                    body = await resp.aread()
                    raise LlmError(f"HTTP {resp.status_code}: {body.decode(errors='replace')[:300]}")
                else:
                    async for ev in self._parse_sse(resp, collected):
                        if ev.usage is not None:
                            usage = ev.usage
                        if ev.delta:
                            yield ev
        except httpx.ReadTimeout as exc:
            raise LlmError(f"Request timed out after {self.timeout_seconds}s: {exc}") from exc
        except httpx.HTTPError as exc:
            raise LlmError(f"OpenAI-compatible request error: {exc}") from exc
        finally:
            if should_close:
                await client.aclose()

        if usage is None:
            usage = build_fallback_usage(system_prompt, user_prompt, "".join(collected))
        yield LlmStreamEvent(delta="", done=True, usage=usage)

    async def _parse_sse(
        self, resp: httpx.Response, collected: list[str]
    ) -> AsyncIterator[LlmStreamEvent]:
        async for line in resp.aiter_lines():
            if not line or not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                data = json.loads(data_str)
            except json.JSONDecodeError:
                continue

            if isinstance(data.get("usage"), dict):
                u = data["usage"]
                p = int(u.get("prompt_tokens", 0))
                c = int(u.get("completion_tokens", 0))
                t = int(u.get("total_tokens", p + c))
                yield LlmStreamEvent(
                    delta="",
                    done=False,
                    usage=TokenUsage(prompt_tokens=p, completion_tokens=c, total_tokens=t, is_estimated=False),
                )

            choices = data.get("choices") or []
            if choices:
                delta_obj = choices[0].get("delta") or {}
                content = delta_obj.get("content") or ""
                if content:
                    collected.append(content)
                    yield LlmStreamEvent(delta=content, done=False)
