from collections.abc import Callable
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class ChatMessage(_Frozen):
    role: Literal["user", "assistant"]
    content: str


class LLMRequest(_Frozen):
    model: str
    messages: tuple[ChatMessage, ...]
    system: str | None = None
    max_tokens: int = 4096
    temperature: float | None = None  # ignored by providers that no longer accept it
    json_schema: dict[str, object] | None = None
    schema_name: str = "output"
    effort: str | None = None  # provider-specific reasoning effort, passed through when supported


class TokenUsage(_Frozen):
    """Tokens billed at one model's rates. `input_tokens` excludes cached and cache-write tokens."""

    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def prompt_tokens(self) -> int:
        return self.input_tokens + self.cached_input_tokens + self.cache_write_tokens


class LLMResult(_Frozen):
    text: str
    model: str  # the model that produced the final answer
    finish_reason: str
    truncated: bool
    refused: bool
    usage: tuple[TokenUsage, ...]
    usage_reported: bool = True  # some compatible endpoints omit usage
    request_id: str | None = None
    served_by_fallback: bool = False

    def total(self, field: str) -> int:
        return sum(int(getattr(u, field)) for u in self.usage)


class EmbeddingRequest(_Frozen):
    model: str
    texts: tuple[str, ...]
    purpose: Literal["document", "query"] = "document"
    dimensions: int | None = None


class EmbeddingResult(_Frozen):
    vectors: list[list[float]]
    model: str
    usage: TokenUsage | None = None
    request_id: str | None = None


class LLMProvider(Protocol):
    provider_id: str

    def generate(self, request: LLMRequest) -> LLMResult: ...


class EmbeddingProvider(Protocol):
    provider_id: str

    def embed(self, request: EmbeddingRequest) -> EmbeddingResult: ...


# --- Interfaces implemented in later phases (transcription: Phase 2, images: Phase 4) ---


class TranscribedWord(_Frozen):
    text: str
    start: float
    end: float
    speaker: str | None = None
    confidence: float | None = None


class TranscriptionRequest(_Frozen):
    audio_url: str  # short-lived presigned URL; providers fetch the audio themselves
    model: str
    language: str | None = None
    diarize: bool = True


class TranscriptionResult(_Frozen):
    language: str | None
    duration_seconds: float
    words: list[TranscribedWord]
    model: str
    diarized: bool = False  # True only when `speaker` labels come from the provider


class TranscriptionProvider(Protocol):
    provider_id: str

    def transcribe(
        self,
        request: TranscriptionRequest,
        on_progress: Callable[[float], None] | None = None,
    ) -> TranscriptionResult:
        """`on_progress(0..1)` may raise (e.g. on cancellation) to stop the work."""
        ...


class ImageRequest(_Frozen):
    prompt: str
    model: str
    width: int
    height: int
    count: int = 1


class GeneratedImage(_Frozen):
    content_type: str
    data: bytes


class ImageProvider(Protocol):
    provider_id: str

    def generate_images(self, request: ImageRequest) -> list[GeneratedImage]: ...
