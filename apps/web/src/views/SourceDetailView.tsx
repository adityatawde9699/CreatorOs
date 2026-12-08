"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { ClaimsPanel } from "@/components/sources/ClaimsPanel";
import { Passage } from "@/components/sources/Passage";
import { SourceSearch } from "@/components/sources/SourceSearch";
import { Empty, Notice, PageHeader, Progress, StatusBadge } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ChunkOut, SectionOut, SourceDetail } from "@/lib/api/types";
import { formatInt, formatPages } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";
import { sourceStatusLabel } from "@/lib/sources";
import { must, useLoad } from "@/lib/useLoad";

const PAGE_SIZE = 50;

export function SourceDetailView() {
  const { id } = useParams<{ id: string }>();
  const source = useLoad(
    async () =>
      must(await api.GET("/sources/{source_id}", { params: { path: { source_id: id } } }), "source"),
    `source-${id}`,
  );
  const reload = source.reload;
  const doc = source.data;

  // Follow whichever job is running for this source, and refresh when it ends.
  const ingest = useJobStream(doc && ["queued", "processing"].includes(doc.status) ? doc.ingest_job_id : null);
  const embed = useJobStream(doc?.embed_job_id);
  const ingestDone = ingest !== null && TERMINAL.has(ingest.status);
  const embedDone = embed !== null && TERMINAL.has(embed.status);
  useEffect(() => {
    if (ingestDone || embedDone) void reload();
  }, [ingestDone, embedDone, reload]);

  if (source.error) return <Notice tone="error">{source.error}</Notice>;
  if (!doc) return <p className="muted">Loading source…</p>;

  return (
    <div className="stack">
      <div className="subtle">
        <Link href="/sources">Sources</Link> / {doc.title}
      </div>
      <PageHeader title={doc.title} description={describe(doc)} />
      <Status doc={doc} ingestStep={ingest?.step ?? null} ingestProgress={ingest?.progress ?? 0} />
      <Actions doc={doc} embedRunning={embed !== null && !TERMINAL.has(embed.status)} embedProgress={embed?.progress ?? 0} onChanged={reload} />
      {doc.status === "ready" ? (
        <>
          <ClaimsPanel doc={doc} />
          <Browse doc={doc} />
          <div className="card">
            <SourceSearch documentIds={[doc.id]} />
          </div>
        </>
      ) : null}
    </div>
  );
}

function describe(doc: SourceDetail): string {
  const parts = [
    doc.page_count ? `${formatInt(doc.page_count)} pages` : null,
    `${formatInt(doc.section_count)} sections`,
    `${formatInt(doc.chunk_count)} passages`,
    doc.parser ? `parsed with ${doc.parser}` : null,
  ];
  return parts.filter(Boolean).join(" · ");
}

function Status({
  doc,
  ingestStep,
  ingestProgress,
}: {
  doc: SourceDetail;
  ingestStep: string | null;
  ingestProgress: number;
}) {
  return (
    <div className="stack" style={{ gap: 8 }}>
      <div className="row">
        <StatusBadge status={doc.status} label={sourceStatusLabel(doc.status)} />
        {["queued", "processing"].includes(doc.status) ? (
          <>
            <span className="subtle">{ingestStep ?? "Waiting for a worker"}</span>
            <Progress value={ingestProgress} label="Indexing progress" />
          </>
        ) : null}
      </div>
      {doc.error ? <Notice tone="error">{doc.error}</Notice> : null}
      {doc.warnings.map((w) => (
        <Notice key={w} tone="warn">
          {w}
        </Notice>
      ))}
    </div>
  );
}

function Actions({
  doc,
  embedRunning,
  embedProgress,
  onChanged,
}: {
  doc: SourceDetail;
  embedRunning: boolean;
  embedProgress: number;
  onChanged: () => Promise<void>;
}) {
  const { canWrite } = useAuth();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const embedded = Math.max(0, ...doc.embeddings.map((e) => e.chunks));
  const busyIngest = ["queued", "processing"].includes(doc.status);

  async function act(path: "/sources/{source_id}/reingest" | "/sources/{source_id}/embed") {
    setBusy(true);
    setError(null);
    const { data, error: err } = await api.POST(path, { params: { path: { source_id: doc.id } } });
    setBusy(false);
    if (!data) setError(errorMessage(err, "The request failed."));
    await onChanged();
  }

  return (
    <div className="card stack" style={{ gap: 10 }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <div>
          <div style={{ fontWeight: 550 }}>Semantic search</div>
          <div className="subtle">
            {doc.embeddings.length === 0
              ? doc.embedding_available
                ? "Not built yet. Keyword search works without it."
                : "Off: it needs AI enabled and an embedding provider (Settings → AI providers). Keyword search works without it."
              : doc.embeddings
                  .map((e) => `${e.provider} ${e.model}: ${formatInt(e.chunks)} of ${formatInt(doc.chunk_count)} passages`)
                  .join(" · ")}
          </div>
        </div>
        {canWrite ? (
          <div className="row">
            {embedRunning ? (
              <Progress value={embedProgress} label="Embedding progress" />
            ) : doc.embedding_available && doc.status === "ready" && embedded < doc.chunk_count ? (
              <button type="button" className="btn" disabled={busy} onClick={() => act("/sources/{source_id}/embed")}>
                Build semantic index
              </button>
            ) : null}
            <button
              type="button"
              className="btn btn-ghost"
              disabled={busy || busyIngest}
              onClick={() => act("/sources/{source_id}/reingest")}
            >
              Re-process
            </button>
          </div>
        ) : null}
      </div>
      {doc.embedding_available && doc.embeddings.length === 0 ? (
        <div className="subtle">Building it sends each passage to your embedding provider and is billed by them.</div>
      ) : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
    </div>
  );
}

function Browse({ doc }: { doc: SourceDetail }) {
  const [section, setSection] = useState<SectionOut | null>(null);
  const key = `${doc.id}:${section?.id ?? "all"}`;
  const fetchPage = useCallback(
    async (offset: number) =>
      must(
        await api.GET("/sources/{source_id}/chunks", {
          params: {
            path: { source_id: doc.id },
            query: { section_id: section?.id ?? null, offset, limit: PAGE_SIZE },
          },
        }),
        "passages",
      ),
    [doc.id, section],
  );
  const first = useLoad(() => fetchPage(0), key);
  // Later pages, remembered per section so switching sections never mixes them.
  const [extra, setExtra] = useState<{ key: string; chunks: ChunkOut[]; more: boolean } | null>(null);
  const [moreError, setMoreError] = useState<string | null>(null);
  const later = extra?.key === key ? extra : null;
  const chunks = [...(first.data ?? []), ...(later?.chunks ?? [])];
  const more = later ? later.more : (first.data?.length ?? 0) === PAGE_SIZE;
  const error = first.error ?? moreError;

  async function loadMore() {
    try {
      const page = await fetchPage(chunks.length);
      setMoreError(null);
      setExtra({ key, chunks: [...(later?.chunks ?? []), ...page], more: page.length === PAGE_SIZE });
    } catch (err) {
      setMoreError(err instanceof Error ? err.message : "Could not load passages.");
    }
  }

  return (
    <div className="detail-grid">
      <nav aria-label="Document outline" className="card" style={{ padding: 8 }}>
        <ul className="outline">
          <li>
            <button type="button" aria-pressed={section === null} onClick={() => setSection(null)}>
              <span>All passages</span>
            </button>
          </li>
          {doc.sections.map((s) => (
            <li key={s.id}>
              <button
                type="button"
                aria-pressed={section?.id === s.id}
                onClick={() => setSection(s)}
                style={{ paddingLeft: 8 + Math.max(0, s.level - 1) * 12 }}
              >
                <span>{s.heading ?? "Before the first heading"}</span>
                <span className="subtle">{formatPages(s.page_start, s.page_end)}</span>
              </button>
            </li>
          ))}
        </ul>
      </nav>
      <section aria-label="Passages" className="stack" style={{ gap: 12 }}>
        {error ? <Notice tone="error">{error}</Notice> : null}
        {first.loading ? (
          <p className="muted">Loading passages…</p>
        ) : chunks.length === 0 ? (
          <div className="card">
            <Empty>{section ? "This section has only a heading, no passages." : "No passages."}</Empty>
          </div>
        ) : (
          <ol className="result-list">
            {chunks.map((c) => (
              <li key={c.id}>
                <Passage chunk={c} />
              </li>
            ))}
          </ol>
        )}
        {more ? (
          <button type="button" className="btn" onClick={() => void loadMore()}>
            Show more passages
          </button>
        ) : null}
      </section>
    </div>
  );
}
