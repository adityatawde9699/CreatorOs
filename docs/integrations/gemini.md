# Google Gemini (Gemini Developer API): LLM and embeddings

Status: **implemented, tested with a mocked transport; no live call yet** (billed; needs the owner's approval and key).

Sources checked 2026-12-07:
- aistudio.google.com/docs/structured-output. That page now documents the newer Interactions API (`response_format`), not `generateContent`.
- aistudio.google.com/api-reference/generate-content, for usage metadata and finish reasons.
- The installed SDK `google-genai` 3.7.0 (Apache-2.0).

## How we call it
- Official SDK: `client.models.generate_content` and `client.models.embed_content`. Auth is API key only; Vertex AI is not used. The SDK sends the key in `x-goog-api-key` (observed in tests).
- Structured output: `responseMimeType: application/json` plus `responseJsonSchema`, through `GenerateContentConfig.response_json_schema`.
  - The SDK serialises this field and the tests assert it, but the `generateContent` reference page we read doesn't describe it in detail.
  - **Verify with the first live call.**
  - Some constraint keywords are silently ignored by Gemini, so we strip them and validate locally.
- Thinking: parts marked `thought` are excluded from the answer. `thoughtsTokenCount` is counted as output tokens (the reference says `totalTokenCount` includes thoughts). Billing treatment is not stated on the page we read.
- `promptTokenCount` includes `cachedContentTokenCount` (confirmed in the reference). We store the two separately.
- Refusals: these finish reasons are treated as policy stops: `SAFETY`, `PROHIBITED_CONTENT`, `BLOCKLIST`, `SPII`, `RECITATION`, `LANGUAGE`, and the `IMAGE_*` policy reasons. A `promptFeedback.blockReason` is a refusal too. `MAX_TOKENS` means truncated. Finish reasons unknown to the SDK enum are kept as strings.
- **Embeddings gotcha (found in SDK source and covered by a test):**
  - For "multimodal" embedding models (any `gemini*` model except `gemini-embedding-001`/`-exp`), the SDK merges a plain list of strings into ONE multi-part input, returning one vector.
  - The fix: we send one `Content` per text.
  - We pass `taskType` `RETRIEVAL_DOCUMENT` or `RETRIEVAL_QUERY`.
- Error mapping: same status table as Anthropic (`APIError.code`).

## Prices
Not seeded. Set with `creatoros.cli set-price gemini …` once verified.
