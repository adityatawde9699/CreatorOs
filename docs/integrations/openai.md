# OpenAI: LLM and embeddings

Status: **implemented, tested with a mocked transport; no live call yet** (billed; needs the owner's approval and key).

Sources checked 2026-12-07: developers.openai.com/api/docs/guides/structured-outputs (the "Supported schemas" section) and the installed SDK `openai` 3.65.0 (Apache-2.0).

## How we call it
- Official SDK: `chat.completions.create` and `embeddings.create`, using `max_completion_tokens`. `reasoning_effort` is passed when a caller sets an effort.
- Structured output: `response_format = {"type": "json_schema", "json_schema": {"name", "schema", "strict": true}}`.
  - Strict mode: every property is required (optional means nullable), `additionalProperties: false`, and the root must be an object (no root `anyOf`).
  - Limits: 5000 properties, 10 nesting levels, 1000 enum values.
  - Unsupported keywords: `allOf`, `not`, `if/then/else`, `dependent*`.
  - Supported on `gpt-4o-2024-08-06` and later. Older models only have JSON mode.
- Refusals arrive as `message.refusal`, or as `finish_reason == "content_filter"`. `finish_reason == "length"` means the output was truncated.
- Usage: `prompt_tokens` includes `prompt_tokens_details.cached_tokens`. We store uncached and cached input separately.
- Embeddings: results are re-sorted by `index`, and `dimensions` is passed when set.

## Prices
Not seeded: no verified current price list was available. Costs show as unknown, and calls are refused when the workspace has a budget, until an operator runs `python -m creatoros.cli set-price openai <model> --input … --output … --source "<url, date>"`.
