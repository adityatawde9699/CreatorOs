# OpenAI-compatible providers (Groq, Mistral, DeepSeek, Together, OpenRouter, xAI, Fireworks, self-hosted)

Status:
- **Self-hosted llama.cpp: verified live on 2026-12-07.**
  - `llama-server` 8681 with Qwen3-4B-Instruct (Q4_K_M) passed the structured-output check through a real API and a real Celery worker.
  - Its usage was reported (122 input / 19 output tokens).
  - Qwen2.5-0.5B with `--embeddings --pooling mean` returned 896-dimension vectors.
  - Without `--pooling`, llama-server returns 400 "Pooling type 'none' is not OAI compatible". That error was classified correctly.
- **The cloud presets are not yet verified live.** Their base URLs come from the vendors' public docs (`base_url_verified: false` in the catalog API).

## How we call them
- The OpenAI SDK with a preset or custom `base_url`, using `max_tokens`.
- Structured output uses JSON mode (`response_format: {"type": "json_object"}`) plus the schema in the system prompt. Strict `json_schema` support differs per vendor, so we don't rely on it. Output is always validated with Pydantic, and invalid output fails with "does not match the expected format".
- If an endpoint omits `usage`, the call is recorded with unknown cost.
- Self-hosted presets (Ollama, vLLM, llama.cpp, LM Studio) are priced at zero and marked as not sending data to a third party.

## Security
- Custom base URLs go through an SSRF check when saved and again before each call:
  - Credentials in the URL and non-http(s) schemes are rejected.
  - Outside dev/test, only https is allowed, and hosts that resolve to private, loopback, link-local or reserved addresses are rejected.
  - `CREATOROS_ALLOW_PRIVATE_PROVIDER_URLS=true` opts in for self-hosted deployments.
- A platform API key (`CREATOROS_<PROVIDER>_API_KEY`) is only ever sent to that provider's preset URL. It is never sent to a URL a workspace configured.

## Known gap
DNS can change between the check and the connection (DNS rebinding). Pinning the resolved IP in the transport is future work.
