from typing import Any

import httpx
import httpx2
from google import genai
from google.genai import errors, types

from creatoros.ai.errors import ProviderUnavailableError, from_status
from creatoros.ai.types import (
    EmbeddingRequest,
    EmbeddingResult,
    LLMRequest,
    LLMResult,
    TokenUsage,
)

# Policy stops, from the generateContent reference (checked 2026-12-07).
_BLOCKED = {
    "SAFETY",
    "PROHIBITED_CONTENT",
    "BLOCKLIST",
    "SPII",
    "RECITATION",
    "LANGUAGE",
    "IMAGE_SAFETY",
    "IMAGE_PROHIBITED_CONTENT",
    "IMAGE_RECITATION",
}
_TRANSPORT_ERRORS = (httpx.TransportError, httpx2.TransportError, ConnectionError, TimeoutError)


class GeminiProvider:
    """Gemini via the official google-genai SDK (Gemini Developer API, API-key auth)."""

    provider_id = "gemini"

    def __init__(self, api_key: str, *, timeout: float = 300.0, http_client: Any = None) -> None:
        options = types.HttpOptions(timeout=int(timeout * 1000), httpx_client=http_client)
        self.client = genai.Client(api_key=api_key, http_options=options)

    def _call(self, fn: Any, **kwargs: Any) -> Any:
        try:
            return fn(**kwargs)
        except errors.APIError as exc:
            raise from_status("Gemini", exc.code, exc.status, exc.message) from exc
        except _TRANSPORT_ERRORS as exc:
            raise ProviderUnavailableError("Could not reach Gemini; will retry.") from exc

    def generate(self, request: LLMRequest) -> LLMResult:
        contents = [
            types.Content(
                role="user" if m.role == "user" else "model", parts=[types.Part(text=m.content)]
            )
            for m in request.messages
        ]
        config = types.GenerateContentConfig(
            system_instruction=request.system,
            max_output_tokens=request.max_tokens,
            temperature=request.temperature,
        )
        if request.json_schema is not None:
            config.response_mime_type = "application/json"
            config.response_json_schema = request.json_schema
        resp = self._call(
            self.client.models.generate_content,
            model=request.model,
            contents=contents,
            config=config,
        )

        candidate = resp.candidates[0] if resp.candidates else None
        raw = candidate.finish_reason if candidate else None
        # Newer API values may not be in the SDK's enum yet and arrive as plain strings.
        finish = (getattr(raw, "name", None) or str(raw)) if raw else None
        prompt_blocked = bool(resp.prompt_feedback and resp.prompt_feedback.block_reason)
        text = ""
        if candidate and candidate.content and candidate.content.parts:
            text = "".join(
                p.text
                for p in candidate.content.parts
                if p.text and not getattr(p, "thought", False)
            )
        um = resp.usage_metadata
        model = resp.model_version or request.model
        if um is not None:
            prompt = um.prompt_token_count or 0
            cached = um.cached_content_token_count or 0
            usage = TokenUsage(
                model=model,
                input_tokens=max(0, prompt - cached),
                cached_input_tokens=cached,
                # Thinking tokens are billed as output.
                output_tokens=(um.candidates_token_count or 0) + (um.thoughts_token_count or 0),
            )
        else:
            usage = TokenUsage(model=model)
        return LLMResult(
            text=text,
            model=model,
            finish_reason=finish or ("PROMPT_BLOCKED" if prompt_blocked else "UNKNOWN"),
            truncated=finish == "MAX_TOKENS",
            refused=prompt_blocked or finish in _BLOCKED,
            usage=(usage,),
            usage_reported=um is not None,
            request_id=getattr(resp, "response_id", None),
        )

    def embed(self, request: EmbeddingRequest) -> EmbeddingResult:
        config = types.EmbedContentConfig(
            task_type="RETRIEVAL_QUERY" if request.purpose == "query" else "RETRIEVAL_DOCUMENT",
            output_dimensionality=request.dimensions,
        )
        resp = self._call(
            self.client.models.embed_content,
            model=request.model,
            # One Content per text: the SDK merges a plain list of strings into a single
            # multi-part input (one vector) for multimodal embedding models.
            contents=[types.Content(parts=[types.Part(text=t)]) for t in request.texts],
            config=config,
        )
        embeddings = resp.embeddings or []
        if len(embeddings) != len(request.texts):
            raise from_status("Gemini", 502, "embedding_count_mismatch")
        um = resp.usage_metadata  # may be absent; then usage (and cost) is unknown
        return EmbeddingResult(
            vectors=[list(e.values or []) for e in embeddings],
            model=request.model,
            usage=TokenUsage(model=request.model, input_tokens=um.prompt_token_count or 0)
            if um is not None and um.prompt_token_count is not None
            else None,
        )
