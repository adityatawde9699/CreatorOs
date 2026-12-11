"""Supported AI providers.

First-party adapters use each vendor's official SDK. Everything else speaks the OpenAI
Chat Completions protocol through the `openai_compatible` adapter with a preset base URL.
Preset URLs marked `base_url_verified=False` come from the vendors' public docs but have
not been exercised by a live smoke test in this project yet.
"""

from dataclasses import dataclass
from typing import Literal

Kind = Literal["anthropic", "openai", "gemini", "openai_compatible", "local_whisper"]
StructuredMode = Literal["native", "json_schema", "json_object"]


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    name: str
    kind: Kind
    capabilities: frozenset[str]
    data_destination: str
    default_base_url: str | None = None
    local: bool = False  # self-hosted inference: no per-token cost, no third-party data transfer
    requires_api_key: bool = True
    structured_mode: StructuredMode = "json_object"
    max_tokens_field: str = "max_tokens"
    base_url_verified: bool = False
    docs_url: str | None = None
    models: tuple[str, ...] = ()  # when set, the only model IDs accepted


LLM = frozenset({"llm"})
LLM_EMBED = frozenset({"llm", "embedding"})
TRANSCRIBE = frozenset({"transcription"})
# Whisper sizes the local provider can load (see providers/local_whisper.py for their repos).
WHISPER_MODELS = (
    "tiny",
    "base",
    "small",
    "medium",
    "large-v3",
    "large-v3-turbo",
    "distil-large-v3",
)

_SPECS = [
    ProviderSpec(
        "anthropic",
        "Anthropic (Claude)",
        "anthropic",
        LLM,
        "Anthropic API (cloud)",
        structured_mode="native",
        base_url_verified=True,
        docs_url="https://platform.claude.com/docs",
    ),
    ProviderSpec(
        "openai",
        "OpenAI",
        "openai",
        LLM_EMBED,
        "OpenAI API (cloud)",
        structured_mode="json_schema",
        max_tokens_field="max_completion_tokens",
        base_url_verified=True,
        docs_url="https://platform.openai.com/docs",
    ),
    ProviderSpec(
        "gemini",
        "Google Gemini",
        "gemini",
        LLM_EMBED,
        "Google Gemini API (cloud)",
        structured_mode="native",
        base_url_verified=True,
        docs_url="https://ai.google.dev",
    ),
    ProviderSpec(
        "groq",
        "Groq",
        "openai_compatible",
        LLM,
        "Groq (cloud)",
        default_base_url="https://api.groq.com/openai/v1",
    ),
    ProviderSpec(
        "mistral",
        "Mistral AI",
        "openai_compatible",
        LLM_EMBED,
        "Mistral AI (cloud)",
        default_base_url="https://api.mistral.ai/v1",
    ),
    ProviderSpec(
        "deepseek",
        "DeepSeek",
        "openai_compatible",
        LLM,
        "DeepSeek (cloud)",
        default_base_url="https://api.deepseek.com/v1",
    ),
    ProviderSpec(
        "together",
        "Together AI",
        "openai_compatible",
        LLM_EMBED,
        "Together AI (cloud)",
        default_base_url="https://api.together.xyz/v1",
    ),
    ProviderSpec(
        "openrouter",
        "OpenRouter",
        "openai_compatible",
        LLM,
        "OpenRouter (cloud), which forwards to the selected model's provider",
        default_base_url="https://openrouter.ai/api/v1",
    ),
    ProviderSpec(
        "xai",
        "xAI (Grok)",
        "openai_compatible",
        LLM,
        "xAI (cloud)",
        default_base_url="https://api.x.ai/v1",
    ),
    ProviderSpec(
        "fireworks",
        "Fireworks AI",
        "openai_compatible",
        LLM_EMBED,
        "Fireworks AI (cloud)",
        default_base_url="https://api.fireworks.ai/inference/v1",
    ),
    ProviderSpec(
        "ollama",
        "Ollama (self-hosted)",
        "openai_compatible",
        LLM_EMBED,
        "Your Ollama server",
        default_base_url="http://localhost:11434/v1",
        local=True,
        requires_api_key=False,
    ),
    ProviderSpec(
        "vllm",
        "vLLM (self-hosted)",
        "openai_compatible",
        LLM_EMBED,
        "Your vLLM server",
        default_base_url="http://localhost:8000/v1",
        local=True,
        requires_api_key=False,
    ),
    ProviderSpec(
        "llamacpp",
        "llama.cpp server (self-hosted)",
        "openai_compatible",
        LLM_EMBED,
        "Your llama.cpp server",
        default_base_url="http://localhost:8080/v1",
        local=True,
        requires_api_key=False,
    ),
    ProviderSpec(
        "lmstudio",
        "LM Studio (self-hosted)",
        "openai_compatible",
        LLM_EMBED,
        "Your LM Studio server",
        default_base_url="http://localhost:1234/v1",
        local=True,
        requires_api_key=False,
    ),
    ProviderSpec(
        "faster_whisper",
        "Whisper on this server (faster-whisper)",
        "local_whisper",
        TRANSCRIBE,
        "This server: audio never leaves it",
        local=True,
        requires_api_key=False,
        docs_url="https://github.com/SYSTRAN/faster-whisper",
        models=WHISPER_MODELS,
    ),
    ProviderSpec(
        "custom",
        "Other OpenAI-compatible endpoint",
        "openai_compatible",
        LLM_EMBED,
        "The endpoint you configure",
        requires_api_key=False,
    ),
]

PROVIDERS: dict[str, ProviderSpec] = {s.id: s for s in _SPECS}


def get_spec(provider_id: str) -> ProviderSpec:
    try:
        return PROVIDERS[provider_id]
    except KeyError:
        raise ValueError(f"Unknown provider {provider_id!r}") from None


def platform_key_env(provider_id: str) -> str:
    return f"CREATOROS_{provider_id.upper()}_API_KEY"
