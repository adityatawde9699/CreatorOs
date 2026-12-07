"use client";

import { useState } from "react";

import { Notice } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { SearchOut } from "@/lib/api/types";
import { formatInt } from "@/lib/format";

import { Passage } from "./Passage";

/** Search passages across all sources, or within the given ones. */
export function SourceSearch({ documentIds }: { documentIds?: string[] }) {
  const [query, setQuery] = useState("");
  const [semantic, setSemantic] = useState(true);
  const [result, setResult] = useState<{ query: string; data: SearchOut } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(e: React.FormEvent) {
    e.preventDefault();
    const q = query.trim();
    if (!q) return;
    setBusy(true);
    setError(null);
    const { data, error: err } = await api.POST("/sources/search", {
      body: { query: q, semantic, limit: 10, context: 1, document_ids: documentIds ?? null },
    });
    setBusy(false);
    if (!data) {
      setError(errorMessage(err, "Search failed."));
      return;
    }
    setResult({ query: q, data });
  }

  return (
    <section aria-labelledby="search-heading" className="stack" style={{ gap: 12 }}>
      <h2 id="search-heading" style={{ margin: 0, fontSize: "1.0625rem" }}>
        Search evidence
      </h2>
      <form className="row" onSubmit={run} role="search">
        <label className="visually-hidden" htmlFor="evidence-query">
          Search passages
        </label>
        <input
          id="evidence-query"
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="e.g. effect of tree cover on night temperatures"
          maxLength={1000}
          style={{ flex: "1 1 280px" }}
        />
        <label className="check">
          <input type="checkbox" checked={semantic} onChange={(e) => setSemantic(e.target.checked)} />
          Semantic matching
        </label>
        <button type="submit" className="btn btn-primary" disabled={busy || !query.trim()}>
          {busy ? "Searching…" : "Search"}
        </button>
      </form>
      {error ? <Notice tone="error">{error}</Notice> : null}
      {result ? <Results query={result.query} data={result.data} /> : null}
    </section>
  );
}

function Results({ query, data }: { query: string; data: SearchOut }) {
  return (
    <div className="stack" style={{ gap: 12 }} aria-live="polite">
      <p className="subtle" style={{ margin: 0 }}>
        {data.passages.length === 0 ? "No passages matched" : `${data.passages.length} passages`} ·{" "}
        {data.mode === "hybrid" ? "keyword + semantic" : "keyword"} search over{" "}
        {formatInt(data.chunks_in_scope)} passages
      </p>
      {data.notice ? <Notice tone="info">{data.notice}</Notice> : null}
      <ol className="result-list">
        {data.passages.map((p) => (
          <li key={p.chunk.id} className="stack" style={{ gap: 8 }}>
            <Passage chunk={p.chunk} query={query} source={p.document_title} />
            <div className="result-scores">
              {p.fulltext_rank !== null ? `Keyword rank ${p.fulltext_rank}` : "No keyword match"} ·{" "}
              {p.vector_rank !== null
                ? `semantic rank ${p.vector_rank} (cosine distance ${p.vector_distance?.toFixed(3)})`
                : data.mode === "hybrid"
                  ? "not in semantic top results"
                  : "semantic not used"}{" "}
              · fused score {p.fused_score.toFixed(4)}
            </div>
            {p.before.length + p.after.length > 0 ? (
              <details>
                <summary className="subtle">Show surrounding text in this section</summary>
                <div className="stack passage-context" style={{ gap: 8, marginTop: 8 }}>
                  {p.before.map((c) => (
                    <Passage key={c.id} chunk={c} />
                  ))}
                  <div className="subtle">[the matched passage]</div>
                  {p.after.map((c) => (
                    <Passage key={c.id} chunk={c} />
                  ))}
                </div>
              </details>
            ) : null}
          </li>
        ))}
      </ol>
    </div>
  );
}
