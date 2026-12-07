"""Adapters against the real SDKs with a mocked HTTP transport: request shapes, usage
accounting, refusal/truncation flags and error classification."""

import json

import httpx2
import pytest
from pydantic import BaseModel

from creatoros.ai.errors import (
    ProviderAuthError,
    ProviderBillingError,
    ProviderRequestError,
    ProviderUnavailableError,
)
from creatoros.ai.providers.anthropic_llm import FALLBACK_BETA, AnthropicLLM
from creatoros.ai.providers.gemini import GeminiProvider
from creatoros.ai.providers.openai_compat import OpenAICompatible
from creatoros.ai.schema import strict_json_schema
from creatoros.ai.types import ChatMessage, EmbeddingRequest, LLMRequest
from creatoros.jobs.errors import RetryableJobError
from tests.ai_fakes import (
    FakeHTTP,
    anthropic_error,
    anthropic_message,
    gemini_content,
    gemini_error,
    openai_chat,
    openai_embeddings,
)

pytestmark = pytest.mark.no_db


class Answer(BaseModel):
    title: str
    score: int | None


SCHEMA = strict_json_schema(Answer)


def request(model: str, **kw: object) -> LLMRequest:
    return LLMRequest(
        model=model,
        system="Be precise.",
        messages=(ChatMessage(role="user", content="Hello"),),
        max_tokens=256,
        **kw,  # type: ignore[arg-type]
    )


# --- Anthropic ---


def anthropic(fake: FakeHTTP, **kw: object) -> AnthropicLLM:
    return AnthropicLLM("sk-ant-test", max_retries=0, http_client=fake.client(), **kw)  # type: ignore[arg-type]


def test_anthropic_structured_request_and_usage() -> None:
    fake = FakeHTTP(lambda r: anthropic_message('{"title":"x","score":1}', cache_read=300))
    result = anthropic(fake, refusal_fallback=False).generate(
        request("claude-opus-5-5", json_schema=SCHEMA, temperature=0.2, effort="low")
    )
    body = fake.body()
    assert fake.requests[0].url.path == "/v1/messages"
    assert body["output_config"] == {
        "format": {"type": "json_schema", "schema": SCHEMA},
        "effort": "low",
    }
    assert "temperature" not in body  # rejected by current Claude models
    assert body["system"] == "Be precise."
    assert fake.requests[0].headers["authorization"] == "Bearer sk-ant-test"
    assert result.text == '{"title":"x","score":1}'
    assert result.request_id == "req_test123"
    (usage,) = result.usage
    assert (usage.input_tokens, usage.output_tokens, usage.cached_input_tokens) == (1000, 500, 300)
    assert not result.refused and not result.truncated


def test_anthropic_uses_refusal_fallback_and_keeps_only_final_model_text() -> None:
    content = [
        {"type": "text", "text": "partial from declining model"},
        {
            "type": "fallback",
            "from": {"model": "claude-opus-5-5"},
            "to": {"model": "claude-opus-5"},
            "trigger": {"type": "refusal"},
        },
        {"type": "text", "text": "final answer"},
    ]
    iterations = [
        {
            "type": "message",
            "model": "claude-opus-5-5",
            "input_tokens": 100,
            "output_tokens": 5,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        },
        {
            "type": "fallback_message",
            "model": "claude-opus-5",
            "input_tokens": 100,
            "output_tokens": 50,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        },
    ]
    fake = FakeHTTP(
        lambda r: anthropic_message(
            "", content=content, iterations=iterations, model="claude-opus-5"
        )
    )
    result = anthropic(fake).generate(request("claude-opus-5-5"))
    assert FALLBACK_BETA in fake.requests[0].headers["anthropic-beta"]
    assert fake.body()["fallbacks"] == "default"
    assert result.text == "final answer"
    assert result.served_by_fallback
    assert [(u.model, u.output_tokens) for u in result.usage] == [
        ("claude-opus-5-5", 5),
        ("claude-opus-5", 50),
    ]


def test_anthropic_refusal_and_truncation_flags() -> None:
    fake = FakeHTTP(lambda r: anthropic_message("", stop_reason="refusal"))
    assert anthropic(fake, refusal_fallback=False).generate(request("claude-opus-5-5")).refused
    fake = FakeHTTP(lambda r: anthropic_message("{", stop_reason="max_tokens"))
    assert anthropic(fake).generate(request("claude-haiku-5-5")).truncated
    assert "fallbacks" not in fake.body()  # model without fallback support: plain endpoint


@pytest.mark.parametrize(
    ("status", "error_type", "expected"),
    [
        (401, "authentication_error", ProviderAuthError),
        (400, "invalid_request_error", ProviderRequestError),
        (429, "rate_limit_error", ProviderUnavailableError),
        (529, "overloaded_error", ProviderUnavailableError),
        (500, "api_error", ProviderUnavailableError),
    ],
)
def test_anthropic_errors_are_classified(status: int, error_type: str, expected: type) -> None:
    fake = FakeHTTP(lambda r: anthropic_error(status, error_type))
    with pytest.raises(expected) as info:
        anthropic(fake, refusal_fallback=False).generate(request("claude-opus-5-5"))
    assert isinstance(info.value, RetryableJobError) == (expected is ProviderUnavailableError)
    assert "detail from provider" not in str(info.value)  # provider text is logged, not shown


def test_anthropic_connection_error_is_retryable() -> None:
    def fail(r: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("down")

    with pytest.raises(ProviderUnavailableError):
        anthropic(FakeHTTP(fail)).generate(request("claude-opus-5-5"))


# --- OpenAI and OpenAI-compatible ---


def oai(fake: FakeHTTP, **kw: object) -> OpenAICompatible:
    args: dict[str, object] = {
        "structured_mode": "json_schema",
        "max_tokens_field": "max_completion_tokens",
        "pass_effort": True,
    }
    args.update(kw)
    return OpenAICompatible(
        "openai", "OpenAI", "sk-test", max_retries=0, http_client=fake.client(), **args
    )  # type: ignore[arg-type]


def test_openai_strict_json_schema_and_cached_tokens() -> None:
    fake = FakeHTTP(lambda r: openai_chat('{"title":"x","score":null}', cached=100))
    result = oai(fake).generate(request("gpt-test", json_schema=SCHEMA, effort="low"))
    body = fake.body()
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "output", "schema": SCHEMA, "strict": True},
    }
    assert body["max_completion_tokens"] == 256 and "max_tokens" not in body
    assert body["reasoning_effort"] == "low"
    assert body["messages"][0] == {"role": "system", "content": "Be precise."}
    (usage,) = result.usage
    assert (usage.input_tokens, usage.cached_input_tokens, usage.output_tokens) == (20, 100, 30)
    assert result.request_id == "req_oai"


def test_compatible_provider_uses_json_mode_with_schema_instruction() -> None:
    fake = FakeHTTP(lambda r: openai_chat('{"title":"x","score":2}', usage=False))
    groq = oai(
        fake,
        structured_mode="json_object",
        max_tokens_field="max_tokens",
        pass_effort=False,
        base_url="https://api.groq.com/openai/v1",
    )
    result = groq.generate(request("llama-test", json_schema=SCHEMA, effort="low"))
    body = fake.body()
    assert str(fake.requests[0].url) == "https://api.groq.com/openai/v1/chat/completions"
    assert body["response_format"] == {"type": "json_object"}
    assert json.dumps(SCHEMA, sort_keys=True) in body["messages"][0]["content"]
    assert "reasoning_effort" not in body and body["max_tokens"] == 256
    assert not result.usage_reported  # endpoint omitted usage: cost will be unknown


def test_openai_refusal_and_length() -> None:
    fake = FakeHTTP(lambda r: openai_chat(None, refusal="I can't help with that"))
    assert oai(fake).generate(request("gpt-test")).refused
    fake = FakeHTTP(lambda r: openai_chat("{", finish_reason="length"))
    assert oai(fake).generate(request("gpt-test")).truncated


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, ProviderAuthError),
        (402, ProviderBillingError),
        (404, ProviderRequestError),
        (429, ProviderUnavailableError),
        (503, ProviderUnavailableError),
    ],
)
def test_openai_errors_are_classified(status: int, expected: type) -> None:
    fake = FakeHTTP(lambda r: httpx2.Response(status, json={"error": {"message": "m"}}))
    with pytest.raises(expected):
        oai(fake).generate(request("gpt-test"))


def test_openai_embeddings_sorted_by_index() -> None:
    fake = FakeHTTP(lambda r: openai_embeddings([[0.1, 0.2], [0.3, 0.4]]))
    result = oai(fake).embed(EmbeddingRequest(model="embed-test", texts=("a", "b"), dimensions=2))
    assert result.vectors == [[0.1, 0.2], [0.3, 0.4]]
    body = fake.body()
    assert (body["model"], body["input"], body["dimensions"]) == ("embed-test", ["a", "b"], 2)
    assert result.usage is not None and result.usage.input_tokens == 8


# --- Gemini ---


def gemini(fake: FakeHTTP) -> GeminiProvider:
    return GeminiProvider("gem-key", http_client=fake.client())


def test_gemini_structured_request_usage_and_thought_filtering() -> None:
    fake = FakeHTTP(
        lambda r: gemini_content('{"title":"x","score":3}', cached=50, thought_text="thinking...")
    )
    result = gemini(fake).generate(request("gemini-test", json_schema=SCHEMA, temperature=0.3))
    req = fake.requests[0]
    assert req.url.path.endswith("/models/gemini-test:generateContent")
    assert req.headers["x-goog-api-key"] == "gem-key"
    body = fake.body()
    config = body["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    assert config["responseJsonSchema"] == SCHEMA
    assert config["maxOutputTokens"] == 256 and config["temperature"] == 0.3
    assert body["systemInstruction"]["parts"][0]["text"] == "Be precise."
    assert result.text == '{"title":"x","score":3}'  # thought parts excluded
    (usage,) = result.usage
    # 200 prompt incl. 50 cached; 40 answer + 60 thinking tokens billed as output
    assert (usage.input_tokens, usage.cached_input_tokens, usage.output_tokens) == (150, 50, 100)
    assert result.model == "gemini-test-001"


def test_gemini_safety_block_and_max_tokens() -> None:
    fake = FakeHTTP(lambda r: gemini_content("", finish="SAFETY"))
    assert gemini(fake).generate(request("gemini-test")).refused
    fake = FakeHTTP(lambda r: gemini_content("{", finish="MAX_TOKENS"))
    assert gemini(fake).generate(request("gemini-test")).truncated


@pytest.mark.parametrize(
    ("status", "text", "expected"),
    [
        (400, "INVALID_ARGUMENT", ProviderRequestError),
        (403, "PERMISSION_DENIED", ProviderAuthError),
        (429, "RESOURCE_EXHAUSTED", ProviderUnavailableError),
        (503, "UNAVAILABLE", ProviderUnavailableError),
    ],
)
def test_gemini_errors_are_classified(status: int, text: str, expected: type) -> None:
    fake = FakeHTTP(lambda r: gemini_error(status, text))
    with pytest.raises(expected):
        gemini(fake).generate(request("gemini-test"))


def test_gemini_embeddings() -> None:
    def handler(r: httpx2.Request) -> httpx2.Response:
        n = len(json.loads(r.content)["requests"])
        return httpx2.Response(200, json={"embeddings": [{"values": [i, 0.5]} for i in range(n)]})

    fake = FakeHTTP(handler)
    result = gemini(fake).embed(
        EmbeddingRequest(model="gemini-embedding-2", texts=("a", "b"), purpose="query")
    )
    # Multimodal embedding models: each text must stay a separate input (one vector each).
    assert result.vectors == [[0, 0.5], [1, 0.5]]
    assert len(fake.body()["requests"]) == 2
    assert fake.requests[0].url.path.endswith(":batchEmbedContents")
    first = fake.body()["requests"][0]
    assert first["taskType"] == "RETRIEVAL_QUERY"
