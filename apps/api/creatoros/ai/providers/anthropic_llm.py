from typing import Any

import anthropic

from creatoros.ai.errors import ProviderUnavailableError, from_status
from creatoros.ai.types import LLMRequest, LLMResult, TokenUsage

# Models that accept the server-side refusal fallback (beta). On a policy decline the API
# re-runs the request on a fallback model chosen by refusal category, within the same call.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
FALLBACK_MODELS = frozenset(
    {
        "claude-fable-5-2",
        "claude-fable-5-1",
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-sonnet-5-5",
    }
)


class AnthropicLLM:
    """Claude via the official Anthropic SDK (Messages API).

    No `temperature`: current API versions reject sampling parameters. Thinking is left at
    the model's default (adaptive on current models); depth is controlled with `effort`.
    """

    provider_id = "anthropic"

    def __init__(
        self,
        api_key: str | None,
        *,
        refusal_fallback: bool = True,
        timeout: float = 300.0,
        max_retries: int = 2,
        http_client: Any = None,
    ) -> None:
        kwargs: dict[str, Any] = {"timeout": timeout, "max_retries": max_retries}
        if api_key is not None:  # None: let the SDK resolve credentials (dev only)
            kwargs["api_key"] = api_key
        if http_client is not None:
            kwargs["http_client"] = http_client
        self.client = anthropic.Anthropic(**kwargs)
        self.refusal_fallback = refusal_fallback

    def generate(self, request: LLMRequest) -> LLMResult:
        params: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
        }
        if request.system:
            params["system"] = request.system
        output_config: dict[str, Any] = {}
        if request.json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": request.json_schema}
        if request.effort:
            output_config["effort"] = request.effort
        if output_config:
            params["output_config"] = output_config

        try:
            if self.refusal_fallback and request.model in FALLBACK_MODELS:
                message: Any = self.client.beta.messages.create(
                    **params, betas=[FALLBACK_BETA], fallbacks="default"
                )
            else:
                message = self.client.messages.create(**params)
        except anthropic.APIStatusError as exc:
            body = exc.body if isinstance(exc.body, dict) else {}
            err = body.get("error", {}) if isinstance(body.get("error"), dict) else {}
            raise from_status(
                "Anthropic", exc.status_code, err.get("type"), str(err.get("message", ""))
            ) from exc
        except anthropic.APIConnectionError as exc:  # includes timeouts
            raise ProviderUnavailableError("Could not reach Anthropic; will retry.") from exc

        text = _final_text(message.content)
        return LLMResult(
            text=text,
            model=message.model,
            finish_reason=str(message.stop_reason),
            truncated=message.stop_reason == "max_tokens",
            refused=message.stop_reason == "refusal",
            usage=_usage(message),
            request_id=getattr(message, "_request_id", None),
            served_by_fallback=_used_fallback(message),
        )


def _usage(message: Any) -> tuple[TokenUsage, ...]:
    u = message.usage
    iterations = getattr(u, "iterations", None)
    if iterations:  # per-model breakdown, e.g. when a fallback model ran
        return tuple(
            TokenUsage(
                model=getattr(it, "model", None) or message.model,
                input_tokens=it.input_tokens or 0,
                output_tokens=it.output_tokens or 0,
                cached_input_tokens=it.cache_read_input_tokens or 0,
                cache_write_tokens=it.cache_creation_input_tokens or 0,
            )
            for it in iterations
        )
    return (
        TokenUsage(
            model=message.model,
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cached_input_tokens=u.cache_read_input_tokens or 0,
            cache_write_tokens=u.cache_creation_input_tokens or 0,
        ),
    )


def _used_fallback(message: Any) -> bool:
    iterations = getattr(message.usage, "iterations", None) or []
    return any(getattr(it, "type", None) == "fallback_message" for it in iterations)


def _final_text(content: list[Any]) -> str:
    """Text of the model that produced the answer.

    After a server-side fallback, text before the last `fallback` block is the declining
    model's partial output and must not be mixed into the answer.
    """
    start = 0
    for i, block in enumerate(content):
        if getattr(block, "type", None) == "fallback":
            start = i + 1
    return "".join(b.text for b in content[start:] if getattr(b, "type", None) == "text")
