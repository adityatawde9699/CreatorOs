"""OpenAI, and every provider that speaks the OpenAI Chat Completions / Embeddings protocol."""

from typing import Any

import openai

from creatoros.ai.errors import ProviderUnavailableError, from_status
from creatoros.ai.schema import schema_instruction
from creatoros.ai.types import (
    EmbeddingRequest,
    EmbeddingResult,
    LLMRequest,
    LLMResult,
    TokenUsage,
)


class OpenAICompatible:
    def __init__(
        self,
        provider_id: str,
        provider_name: str,
        api_key: str,
        *,
        base_url: str | None = None,
        structured_mode: str = "json_object",
        max_tokens_field: str = "max_tokens",
        pass_effort: bool = False,
        timeout: float = 300.0,
        max_retries: int = 2,
        http_client: Any = None,
    ) -> None:
        kwargs: dict[str, Any] = {
            "api_key": api_key,
            "timeout": timeout,
            "max_retries": max_retries,
        }
        if base_url:
            kwargs["base_url"] = base_url
        if http_client is not None:
            kwargs["http_client"] = http_client
        self.client = openai.OpenAI(**kwargs)
        self.provider_id = provider_id
        self.provider_name = provider_name
        self.structured_mode = structured_mode
        self.max_tokens_field = max_tokens_field
        self.pass_effort = pass_effort

    def _call(self, fn: Any, **kwargs: Any) -> Any:
        try:
            return fn(**kwargs)
        except openai.APIStatusError as exc:
            body = exc.body if isinstance(exc.body, dict) else {}
            raise from_status(
                self.provider_name, exc.status_code, body.get("type"), str(body.get("message", ""))
            ) from exc
        except openai.APIConnectionError as exc:  # includes timeouts
            raise ProviderUnavailableError(
                f"Could not reach {self.provider_name}; will retry."
            ) from exc

    def generate(self, request: LLMRequest) -> LLMResult:
        system = request.system or ""
        kwargs: dict[str, Any] = {"model": request.model, self.max_tokens_field: request.max_tokens}
        if request.json_schema is not None:
            if self.structured_mode == "json_schema":
                kwargs["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": request.schema_name,
                        "schema": request.json_schema,
                        "strict": True,
                    },
                }
            else:
                kwargs["response_format"] = {"type": "json_object"}
                system = (system + "\n\n" if system else "") + schema_instruction(
                    request.json_schema
                )
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature
        if request.effort and self.pass_effort:
            kwargs["reasoning_effort"] = request.effort
        messages: list[dict[str, str]] = [{"role": "system", "content": system}] if system else []
        messages += [{"role": m.role, "content": m.content} for m in request.messages]
        kwargs["messages"] = messages

        resp = self._call(self.client.chat.completions.create, **kwargs)
        if not resp.choices:
            raise from_status(self.provider_name, 502, "empty_response")
        choice = resp.choices[0]
        message = choice.message
        refused = (
            bool(getattr(message, "refusal", None)) or choice.finish_reason == "content_filter"
        )
        usage = resp.usage
        if usage is not None:
            details = getattr(usage, "prompt_tokens_details", None)
            cached = (getattr(details, "cached_tokens", None) or 0) if details else 0
            token_usage = TokenUsage(
                model=resp.model or request.model,
                input_tokens=max(0, (usage.prompt_tokens or 0) - cached),
                output_tokens=usage.completion_tokens or 0,
                cached_input_tokens=cached,
            )
        else:
            token_usage = TokenUsage(model=resp.model or request.model)
        return LLMResult(
            text=message.content or "",
            model=resp.model or request.model,
            finish_reason=str(choice.finish_reason),
            truncated=choice.finish_reason == "length",
            refused=refused,
            usage=(token_usage,),
            usage_reported=usage is not None,
            request_id=getattr(resp, "_request_id", None),
        )

    def embed(self, request: EmbeddingRequest) -> EmbeddingResult:
        kwargs: dict[str, Any] = {"model": request.model, "input": list(request.texts)}
        if request.dimensions:
            kwargs["dimensions"] = request.dimensions
        resp = self._call(self.client.embeddings.create, **kwargs)
        data = sorted(resp.data, key=lambda d: d.index)
        if len(data) != len(request.texts):
            raise from_status(self.provider_name, 502, "embedding_count_mismatch")
        usage = getattr(resp, "usage", None)
        return EmbeddingResult(
            vectors=[list(d.embedding) for d in data],
            model=resp.model or request.model,
            usage=TokenUsage(model=resp.model or request.model, input_tokens=usage.prompt_tokens)
            if usage is not None
            else None,
            request_id=getattr(resp, "_request_id", None),
        )
