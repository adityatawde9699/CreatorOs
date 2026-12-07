"""Fake provider HTTP endpoints: real SDK clients, mocked transport (no network, no cost)."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx2

Handler = Callable[[httpx2.Request], httpx2.Response]


@dataclass
class FakeHTTP:
    handler: Handler
    requests: list[httpx2.Request] = field(default_factory=list)

    def client(self) -> httpx2.Client:
        def record(request: httpx2.Request) -> httpx2.Response:
            request.read()
            self.requests.append(request)
            return self.handler(request)

        return httpx2.Client(transport=httpx2.MockTransport(record))

    def body(self, index: int = -1) -> dict[str, Any]:
        result: dict[str, Any] = json.loads(self.requests[index].content)
        return result


def anthropic_message(
    text: str,
    *,
    model: str = "claude-opus-5-5",
    stop_reason: str = "end_turn",
    input_tokens: int = 1000,
    output_tokens: int = 500,
    cache_read: int = 0,
    cache_write: int = 0,
    content: list[dict[str, Any]] | None = None,
    iterations: list[dict[str, Any]] | None = None,
) -> httpx2.Response:
    usage: dict[str, Any] = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_write,
    }
    if iterations is not None:
        usage["iterations"] = iterations
    return httpx2.Response(
        200,
        headers={"request-id": "req_test123"},
        json={
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content if content is not None else [{"type": "text", "text": text}],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": usage,
        },
    )


def anthropic_error(status: int, error_type: str) -> httpx2.Response:
    return httpx2.Response(
        status,
        json={"type": "error", "error": {"type": error_type, "message": "detail from provider"}},
    )


def openai_chat(
    text: str | None,
    *,
    model: str = "gpt-test",
    finish_reason: str = "stop",
    prompt_tokens: int = 120,
    completion_tokens: int = 30,
    cached: int = 0,
    usage: bool = True,
    refusal: str | None = None,
) -> httpx2.Response:
    body: dict[str, Any] = {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 1,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text, "refusal": refusal},
                "finish_reason": finish_reason,
            }
        ],
    }
    if usage:
        body["usage"] = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
            "prompt_tokens_details": {"cached_tokens": cached},
        }
    return httpx2.Response(200, headers={"x-request-id": "req_oai"}, json=body)


def openai_embeddings(vectors: list[list[float]], *, model: str = "embed-test") -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "object": "list",
            "model": model,
            # Deliberately out of order: the adapter must sort by index.
            "data": [
                {"object": "embedding", "index": i, "embedding": v}
                for i, v in reversed(list(enumerate(vectors)))
            ],
            "usage": {"prompt_tokens": 8, "total_tokens": 8},
        },
    )


def gemini_content(
    text: str,
    *,
    finish: str = "STOP",
    prompt: int = 200,
    candidates: int = 40,
    thoughts: int = 60,
    cached: int = 0,
    thought_text: str | None = None,
) -> httpx2.Response:
    parts: list[dict[str, Any]] = []
    if thought_text:
        parts.append({"text": thought_text, "thought": True})
    parts.append({"text": text})
    return httpx2.Response(
        200,
        json={
            "candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": finish}],
            "usageMetadata": {
                "promptTokenCount": prompt,
                "candidatesTokenCount": candidates,
                "thoughtsTokenCount": thoughts,
                "cachedContentTokenCount": cached,
                "totalTokenCount": prompt + candidates + thoughts,
            },
            "modelVersion": "gemini-test-001",
            "responseId": "resp_gem",
        },
    )


def gemini_error(status: int, status_text: str) -> httpx2.Response:
    return httpx2.Response(
        status, json={"error": {"code": status, "message": "detail", "status": status_text}}
    )
