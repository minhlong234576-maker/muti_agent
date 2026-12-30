"""Factory for multi-provider LLM instances and connection testing."""

from __future__ import annotations

import httpx

from ..models import AgentApiConfig, ProviderKind
from .anthropic import AnthropicProvider, DEFAULT_ANTHROPIC_BASE
from .base import LlmError, LlmProvider
from .gemini import DEFAULT_GEMINI_BASE, GeminiProvider
from .mock import MockLlmProvider
from .openai_compat import OpenAICompatProvider

DEFAULT_BASE_URLS: dict[ProviderKind, str] = {
    ProviderKind.OPENAI: "https://api.openai.com/v1",
    ProviderKind.OPENROUTER: "https://openrouter.ai/api/v1",
    ProviderKind.CUSTOM: "http://localhost:11434/v1",
    ProviderKind.GEMINI: DEFAULT_GEMINI_BASE,
    ProviderKind.ANTHROPIC: DEFAULT_ANTHROPIC_BASE,
}


def create_provider(
    config: AgentApiConfig,
    api_key: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> LlmProvider:
    if config.provider == ProviderKind.MOCK:
        return MockLlmProvider(timeout_seconds=config.timeout_seconds)

    if config.provider == ProviderKind.GEMINI:
        return GeminiProvider(
            model=config.model,
            api_key=api_key or "",
            base_url=config.base_url or DEFAULT_BASE_URLS[ProviderKind.GEMINI],
            timeout_seconds=config.timeout_seconds,
            client=client,
        )

    if config.provider == ProviderKind.ANTHROPIC:
        return AnthropicProvider(
            model=config.model,
            api_key=api_key or "",
            base_url=config.base_url or DEFAULT_BASE_URLS[ProviderKind.ANTHROPIC],
            timeout_seconds=config.timeout_seconds,
            client=client,
        )

    # OPENAI, OPENROUTER, CUSTOM (Ollama / LM Studio)
    base_url = config.base_url.strip() or DEFAULT_BASE_URLS.get(config.provider, "http://localhost:11434/v1")
    return OpenAICompatProvider(
        base_url=base_url,
        model=config.model,
        api_key=api_key,
        timeout_seconds=config.timeout_seconds,
        client=client,
    )


async def test_agent_connection(
    config: AgentApiConfig,
    api_key: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[bool, str]:
    try:
        provider = create_provider(config, api_key=api_key, client=client)
        text, usage = await provider.complete(
            system_prompt="You are a connectivity test probe.",
            user_prompt="ping - reply with a short OK.",
            temperature=0.0,
            max_tokens=32,
        )
        preview = text.strip().replace("\n", " ")[:80]
        return True, f"Connected ({usage.total_tokens} tok): {preview}"
    except LlmError as exc:
        return False, str(exc)
    except Exception as exc:
        return False, f"Unexpected error: {exc}"


test_agent_connection.__test__ = False  # Prevent pytest from collecting this helper as a test
