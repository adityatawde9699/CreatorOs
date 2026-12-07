# Anthropic (Claude): LLM

Status: **implemented, tested with a mocked transport; no live call yet** (a live call is billed and needs the owner's approval and key).

Sources checked 2026-12-07: the structured-outputs page (platform.claude.com/docs/en/build-with-claude/structured-outputs), Anthropic's published model and pricing tables (as of 2026-11-03), and the installed SDK `anthropic` 2.17.0 (Apache-2.0).

## How we call it
- Official Python SDK, `client.messages.create`. The SDK retries itself (`max_retries=2`), and the job system retries after that.
- Auth: the API key goes in `Authorization: Bearer` (SDK 2.x default; observed in tests). `anthropic-version` is set by the SDK (2026-10-21 in 2.17.0).
- Structured output: `output_config.format = {"type": "json_schema", "schema": …}`. All current Claude models support it, from Haiku 4.5 up to Fable 5.2. The text comes back in the `text` content block.
  - Objects must have `additionalProperties: false`.
  - Unsupported keywords: recursive schemas, `oneOf`, `not`, and numeric/length constraints (`minimum`, `maxLength`, …). `minItems` may only be 0 or 1.
  - `creatoros/ai/schema.py` strips these keywords, describes them in words, and Pydantic still enforces them locally.
- Not sent:
  - `temperature`/`top_p`: rejected by current models.
  - Thinking config: models default to adaptive thinking.
  - Depth is controlled with `output_config.effort` when a caller sets it.
- Refusals:
  - `stop_reason == "refusal"` is raised to the user as "The model declined this request."
  - For models that support it (Fable 5.x, Opus 5/5.5, Sonnet 5.5), we opt in to the server-side refusal fallback: beta `server-side-fallback-2026-07-01`, `fallbacks: "default"`.
  - Text before a `fallback` content block belongs to the declining model and is discarded.
  - `usage.iterations` gives the tokens per model, and each part is priced at its own model's rate.
- Usage: `input_tokens`, `output_tokens`, `cache_read_input_tokens` and `cache_creation_input_tokens` are stored separately. Cost comes from `model_price`.

## Errors
| Status | Meaning | Our class |
|---|---|---|
| 400, 404 | invalid request or unknown model | `ProviderRequestError` (permanent) |
| 401, 403 | key or permission | `ProviderAuthError` (permanent) |
| 402 | billing | `ProviderBillingError` (permanent) |
| 408, 409, 429, 5xx, 529 | transient or overloaded | `ProviderUnavailableError` (job retried with backoff) |

Provider error text is logged server-side (truncated) and never shown to users.

## Prices seeded (USD per MTok, input / output / cache read)
- Opus 5.5: 4 / 20 / 0.20
- Sonnet 5.5: 2 / 10 / 0.10
- Fable 5.2: 8 / 40 / 0.20
- Haiku 5.5: 0.10 / 0.50; above 100k prompt tokens 0.50 / 2.50

Cache writes are priced at 1.25× input (the 5-minute TTL). Source: Anthropic's published pricing, as of 2026-11-03. Re-check before billing users.

## Not used yet
Streaming (calls are background jobs, and output limits are small so far), prompt caching breakpoints, the Batches API (50% cheaper, a good fit for bulk claim extraction in Phase 1), and tools.
