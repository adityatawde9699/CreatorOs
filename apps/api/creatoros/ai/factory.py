"""Builds provider clients. Keys never leave this module except into the SDK client."""

from functools import lru_cache
from typing import Any

from creatoros.ai.catalog import ProviderSpec
from creatoros.ai.providers.anthropic_llm import AnthropicLLM
from creatoros.ai.providers.gemini import GeminiProvider
from creatoros.ai.providers.openai_compat import OpenAICompatible
from creatoros.config import get_settings


def build_llm(spec: ProviderSpec, api_key: str | None, base_url: str | None) -> Any:
    return _build(spec.id, api_key, base_url)


def build_transcriber(spec: ProviderSpec) -> Any:
    if spec.kind == "local_whisper":
        from creatoros.ai.providers.local_whisper import LocalWhisper

        return LocalWhisper()
    raise ValueError(f"{spec.name} does not provide transcription")


def build_embedder(
    spec: ProviderSpec, api_key: str | None, base_url: str | None, timeout: float | None = None
) -> Any:
    if "embedding" not in spec.capabilities:
        raise ValueError(f"{spec.name} does not provide embeddings")
    return _build(spec.id, api_key, base_url, timeout)


@lru_cache(maxsize=64)
def _build(
    provider_id: str, api_key: str | None, base_url: str | None, timeout: float | None = None
) -> Any:
    # Cached so SDK connection pools are reused across calls with the same credentials.
    from creatoros.ai.catalog import get_spec

    spec = get_spec(provider_id)
    s = get_settings()
    seconds = timeout or s.ai_request_timeout_seconds
    if spec.kind == "anthropic":
        return AnthropicLLM(
            api_key,
            refusal_fallback=s.anthropic_refusal_fallback,
            timeout=seconds,
        )
    if spec.kind == "gemini":
        assert api_key is not None
        return GeminiProvider(api_key, timeout=seconds)
    return OpenAICompatible(
        spec.id,
        spec.name,
        api_key or "not-required",  # self-hosted servers ignore it; the SDK requires a value
        base_url=base_url,
        structured_mode=spec.structured_mode,
        max_tokens_field=spec.max_tokens_field,
        pass_effort=spec.kind == "openai",
        timeout=seconds,
    )
