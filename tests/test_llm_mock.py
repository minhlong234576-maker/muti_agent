import httpx
import pytest

from app.core.llm import create_provider, test_agent_connection
from app.core.llm.anthropic import AnthropicProvider
from app.core.llm.base import LlmError
from app.core.llm.gemini import GeminiProvider
from app.core.llm.openai_compat import OpenAICompatProvider
from app.core.models import AgentApiConfig, ProviderKind


@pytest.mark.asyncio
async def test_mock_provider_streaming_and_usage():
    cfg = AgentApiConfig(provider=ProviderKind.MOCK, model="simulation-local")
    provider = create_provider(cfg)
    chunks: list[str] = []
    usage = None
    async for ev in provider.stream_complete("You are Atlas", "Build app"):
        if ev.delta:
            chunks.append(ev.delta)
        if ev.done:
            usage = ev.usage

    assert len("".join(chunks)) > 20
    assert usage is not None
    assert usage.total_tokens > 0
    assert usage.is_estimated is False

    ok, msg = await test_agent_connection(cfg)
    assert ok is True
    assert "Connected" in msg


@pytest.mark.asyncio
async def test_openai_compat_stream_fallback_and_estimated_usage():
    def handler(request: httpx.Request) -> httpx.Response:
        sse_body = (
            'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"World"}}]}\n\n'
            "data: [DONE]\n\n"
        ).encode("utf-8")
        return httpx.Response(200, content=sse_body, headers={"Content-Type": "text/event-stream"})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        provider = OpenAICompatProvider(
            base_url="http://localhost:11434/v1",
            model="llama3",
            client=client,
        )
        text, usage = await provider.complete("sys", "user prompt")
        assert text == "Hello World"
        assert usage.is_estimated is True
        assert usage.total_tokens > 0


@pytest.mark.asyncio
async def test_openai_compat_stream_options_400_fallback_and_read_timeout():
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(400, text="stream_options not supported")
        sse = (
            'data: {"choices":[{"delta":{"content":"Fallback OK"}}],'
            '"usage":{"prompt_tokens":12,"completion_tokens":5,"total_tokens":17}}\n\n'
            "data: [DONE]\n\n"
        ).encode("utf-8")
        return httpx.Response(200, content=sse, headers={"Content-Type": "text/event-stream"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenAICompatProvider(base_url="http://localhost:1234/v1", model="local", client=client)
        text, usage = await provider.complete("sys", "hi")
        assert text == "Fallback OK"
        assert usage.total_tokens == 17
        assert usage.is_estimated is False
        assert calls["count"] == 2

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow model")

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler)) as client:
        provider = OpenAICompatProvider(
            base_url="http://localhost:1234/v1", model="slow", timeout_seconds=30, client=client
        )
        with pytest.raises(LlmError, match="timed out"):
            await provider.complete("sys", "hi")


@pytest.mark.asyncio
async def test_gemini_and_anthropic_providers_sse_streaming():
    def gemini_handler(request: httpx.Request) -> httpx.Response:
        sse = (
            'data: {"candidates":[{"content":{"parts":[{"text":"Gemini "}]}}]}\n\n'
            'data: {"candidates":[{"content":{"parts":[{"text":"Reply"}]}}],'
            '"usageMetadata":{"promptTokenCount":10,"candidatesTokenCount":4,"totalTokenCount":14}}\n\n'
        ).encode("utf-8")
        return httpx.Response(200, content=sse, headers={"Content-Type": "text/event-stream"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(gemini_handler)) as client:
        gp = GeminiProvider(model="gemini-2.5-flash", api_key="test-key", client=client)
        text, usage = await gp.complete("sys", "hello")
        assert text == "Gemini Reply"
        assert usage.total_tokens == 14
        assert usage.is_estimated is False

    def anthropic_handler(request: httpx.Request) -> httpx.Response:
        sse = (
            'data: {"type":"message_start","message":{"usage":{"input_tokens":15}}}\n\n'
            'data: {"type":"content_block_delta","delta":{"text":"Claude OK"}}\n\n'
            'data: {"type":"message_delta","usage":{"output_tokens":6}}\n\n'
        ).encode("utf-8")
        return httpx.Response(200, content=sse, headers={"Content-Type": "text/event-stream"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(anthropic_handler)) as client:
        ap = AnthropicProvider(model="claude-sonnet", api_key="test-key", client=client)
        text, usage = await ap.complete("sys", "hello")
        assert text == "Claude OK"
        assert usage.prompt_tokens == 15
        assert usage.completion_tokens == 6
        assert usage.total_tokens == 21
        assert usage.is_estimated is False

    # Missing API key raises LlmError
    with pytest.raises(LlmError):
        await GeminiProvider(model="gemini-2.5-flash", api_key="").complete("sys", "hi")
    with pytest.raises(LlmError):
        await AnthropicProvider(model="claude-sonnet", api_key="").complete("sys", "hi")
