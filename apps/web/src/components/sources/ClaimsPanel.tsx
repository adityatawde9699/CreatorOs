"use client";

import { useEffect, useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { Empty, Notice, Progress, StatusBadge } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ClaimOut, ClaimsPage, ExtractionOut, SourceDetail } from "@/lib/api/types";
import {
  CLAIM_TYPES,
  type ClaimStatus,
  type ClaimType,
  EXTRACTION_STATUS_LABEL,
  claimTypeLabel,
  isActive,
} from "@/lib/claims";
import { formatDate, formatInt } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";
import { must, useLoad } from "@/lib/useLoad";

import { QuotedPassage } from "./QuotedPassage";

const PAGE_SIZE = 100;

export function ClaimsPanel({ doc }: { doc: SourceDetail }) {
  const [status, setStatus] = useState<ClaimStatus>("accepted");
  const [type, setType] = useState<ClaimType | "">("");
  const [runId, setRunId] = useState<string | null>(null);
  const [limit, setLimit] = useState(PAGE_SIZE);
  const page = useLoad(
    async () =>
      must(
        await api.GET("/sources/{source_id}/claims", {
          params: {
            path: { source_id: doc.id },
            query: {
              status,
              claim_type: type || null,
              extraction_id: runId,
              limit,
            },
          },
        }),
        "claims",
      ),
    `${doc.id}:${status}:${type}:${runId ?? "latest"}:${limit}`,
  );
  const data = page.data;
  const run = data?.extraction ?? null;
  const reload = page.reload;

  // Follow a running extraction and refresh as it finishes.
  const job = useJobStream(run && isActive(run.status) ? run.job_id : null);
  const finished = job !== null && TERMINAL.has(job.status);
  useEffect(() => {
    if (finished) void reload();
  }, [finished, reload]);

  return (
    <section className="card stack" aria-labelledby="claims-heading">
      <div className="row" style={{ justifyContent: "space-between", alignItems: "flex-start" }}>
        <div className="stack" style={{ gap: 4 }}>
          <h2 id="claims-heading" style={{ fontSize: "1.05rem", margin: 0 }}>
            Claims
          </h2>
          {data ? <RunSummary page={data} run={run} /> : null}
        </div>
        {data ? (
          <ExtractButton
            doc={doc}
            page={data}
            onStarted={async () => {
              setRunId(null);
              await reload();
            }}
          />
        ) : null}
      </div>
      {page.error ? <Notice tone="error">{page.error}</Notice> : null}
      {run && isActive(run.status) ? (
        <div className="row">
          <span className="subtle">{job?.step ?? "Waiting for a worker"}</span>
          <Progress value={job?.progress ?? 0} label="Claim extraction progress" />
        </div>
      ) : null}
      {run?.status === "failed" && run.error ? <Notice tone="error">{run.error}</Notice> : null}
      {data && data.extractions.length > 1 ? (
        <RunPicker runs={data.extractions} value={run?.id ?? null} onChange={setRunId} />
      ) : null}
      {run ? (
        <>
          <Filters
            run={run}
            status={status}
            type={type}
            onStatus={(s) => {
              setStatus(s);
              setLimit(PAGE_SIZE);
            }}
            onType={(t) => {
              setType(t);
              setLimit(PAGE_SIZE);
            }}
          />
          {page.loading ? (
            <p className="muted">Loading claims…</p>
          ) : (
            <ClaimBrowser
              key={`${run.id}:${status}:${type}`}
              claims={data?.claims ?? []}
              status={status}
            />
          )}
          {data && data.total > data.claims.length ? (
            <button type="button" className="btn" onClick={() => setLimit((n) => n + PAGE_SIZE)}>
              Show more claims ({formatInt(data.total - data.claims.length)} more)
            </button>
          ) : null}
        </>
      ) : null}
    </section>
  );
}

function RunSummary({ page, run }: { page: ClaimsPage; run: ExtractionOut | null }) {
  if (!run) {
    return (
      <p className="subtle" style={{ margin: 0 }}>
        {page.model
          ? "No claims extracted yet. Each accepted claim quotes this source word for word, and every number in it is checked against the quote."
          : "Claim extraction needs AI enabled and a language model (Settings → AI providers)."}
      </p>
    );
  }
  const passages = run.chunks_total - run.chunks_skipped;
  const details = [
    `${run.provider ?? "model pending"}${run.model ? ` ${run.model}` : ""}`,
    `prompt ${run.prompt_ref.split(":")[0]}`,
    `${formatInt(passages)} passages read`,
    run.chunks_skipped ? `${formatInt(run.chunks_skipped)} skipped (references and similar)` : null,
    run.chunks_failed ? `${formatInt(run.chunks_failed)} with unreadable model output` : null,
    formatDate(run.finished_at ?? run.created_at),
  ];
  return (
    <div className="stack" style={{ gap: 2 }}>
      <div className="row" style={{ gap: 8 }}>
        <StatusBadge
          status={run.status === "completed" ? "ready" : run.status === "running" ? "processing" : run.status}
          label={EXTRACTION_STATUS_LABEL[run.status] ?? run.status}
        />
        <span>
          {formatInt(run.accepted_count)} accepted · {formatInt(run.rejected_count)} rejected by the checks ·{" "}
          {formatInt(run.duplicate_count)} duplicates
        </span>
      </div>
      <div className="subtle">{details.filter(Boolean).join(" · ")}</div>
    </div>
  );
}

function ExtractButton({
  doc,
  page,
  onStarted,
}: {
  doc: SourceDetail;
  page: ClaimsPage;
  onStarted: () => Promise<void>;
}) {
  const { canWrite } = useAuth();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!canWrite || !page.model || isActive(page.extractions[0]?.status)) return null;

  async function start() {
    setBusy(true);
    setError(null);
    const { data, error: err } = await api.POST("/sources/{source_id}/claims/extract", {
      params: { path: { source_id: doc.id } },
    });
    setBusy(false);
    if (!data) {
      setError(errorMessage(err, "Could not start claim extraction."));
      return;
    }
    await onStarted();
  }

  return (
    <div className="stack" style={{ gap: 4, alignItems: "flex-end", maxWidth: 340 }}>
      <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void start()}>
        {page.extractions.length ? "Extract again" : "Extract claims"}
      </button>
      <span className="subtle" style={{ textAlign: "right" }}>
        Sends this source&apos;s passages (not its reference list) to {page.model.provider_name} (
        {page.model.model}), billed by them.
      </span>
      {error ? <Notice tone="error">{error}</Notice> : null}
    </div>
  );
}

function RunPicker({
  runs,
  value,
  onChange,
}: {
  runs: ExtractionOut[];
  value: string | null;
  onChange: (id: string | null) => void;
}) {
  return (
    <div className="field" style={{ maxWidth: 420 }}>
      <label htmlFor="claims-run">Extraction run</label>
      <select
        id="claims-run"
        value={value ?? ""}
        onChange={(e) => onChange(e.target.value === runs[0]?.id ? null : e.target.value)}
      >
        {runs.map((r, i) => (
          <option key={r.id} value={r.id}>
            {i === 0 ? "Latest: " : ""}
            {formatDate(r.created_at)} · {r.model ?? "pending"} · {formatInt(r.accepted_count)} accepted
          </option>
        ))}
      </select>
    </div>
  );
}

function Filters({
  run,
  status,
  type,
  onStatus,
  onType,
}: {
  run: ExtractionOut;
  status: ClaimStatus;
  type: ClaimType | "";
  onStatus: (s: ClaimStatus) => void;
  onType: (t: ClaimType | "") => void;
}) {
  const tabs: [ClaimStatus, string, number][] = [
    ["accepted", "Accepted", run.accepted_count],
    ["rejected", "Rejected", run.rejected_count],
    ["duplicate", "Duplicates", run.duplicate_count],
  ];
  return (
    <div className="row" style={{ justifyContent: "space-between" }}>
      <div className="row" role="group" aria-label="Claim status" style={{ gap: 6 }}>
        {tabs.map(([value, label, count]) => (
          <button
            key={value}
            type="button"
            className={status === value ? "btn btn-sm btn-primary" : "btn btn-sm"}
            aria-pressed={status === value}
            onClick={() => onStatus(value)}
          >
            {label} ({formatInt(count)})
          </button>
        ))}
      </div>
      <label className="row" style={{ gap: 6 }}>
        <span className="subtle">Type</span>
        <select value={type} onChange={(e) => onType(e.target.value as ClaimType | "")}>
          <option value="">All types</option>
          {CLAIM_TYPES.map((t) => (
            <option key={t} value={t}>
              {claimTypeLabel(t)}
            </option>
          ))}
        </select>
      </label>
    </div>
  );
}

function ClaimBrowser({ claims, status }: { claims: ClaimOut[]; status: ClaimStatus }) {
  const [selectedId, setSelectedId] = useState<string | null>(claims[0]?.id ?? null);
  const selected = claims.find((c) => c.id === selectedId) ?? null;
  if (claims.length === 0) {
    return (
      <Empty>
        {status === "accepted"
          ? "No accepted claims match."
          : status === "rejected"
            ? "No claims were rejected."
            : "No duplicates."}
      </Empty>
    );
  }
  return (
    <div className="claims-grid">
      <ol className="claim-list" aria-label="Claims">
        {claims.map((c) => (
          <li key={c.id}>
            <button type="button" aria-pressed={c.id === selectedId} onClick={() => setSelectedId(c.id)}>
              <span>{c.statement}</span>
              <ClaimMeta claim={c} />
            </button>
          </li>
        ))}
      </ol>
      <aside className="claim-evidence card" aria-label="Evidence for the selected claim">
        {selected ? <Evidence claim={selected} /> : <Empty>Select a claim to see its source passage.</Empty>}
      </aside>
    </div>
  );
}

function ClaimMeta({ claim }: { claim: ClaimOut }) {
  const qualifiers = Object.entries(claim.qualifiers).map(([k, v]) => `${k}: ${v}`);
  return (
    <span className="claim-meta">
      <span className="badge">{claimTypeLabel(claim.claim_type)}</span>
      {claim.value ? (
        <span className="num">
          {claim.value}
          {claim.unit ? ` ${claim.unit}` : ""}
        </span>
      ) : null}
      {claim.page ? <span>p. {claim.page}</span> : null}
      {qualifiers.length ? <span>{qualifiers.join(" · ")}</span> : null}
      <span title="The model's own estimate of how directly the passage states this claim">
        AI estimate: {claim.confidence} confidence
      </span>
      {claim.rejection_explanation ? <span className="text-danger">{claim.rejection_explanation}</span> : null}
    </span>
  );
}

function Evidence({ claim }: { claim: ClaimOut }) {
  return (
    <div className="stack" style={{ gap: 10 }}>
      <div className="subtle">
        {claim.status === "accepted"
          ? "Supporting quote, found word for word in the source:"
          : claim.status === "duplicate"
            ? "Repeats an earlier claim. Its quote:"
            : "Rejected. The quote the model gave:"}
      </div>
      {claim.status === "rejected" ? <blockquote className="claim-quote">{claim.quote}</blockquote> : null}
      {claim.chunk ? (
        <QuotedPassage chunk={claim.chunk} start={claim.start_char} end={claim.end_char} />
      ) : (
        <Notice tone="warn">The model cited a passage it was not given, so there is nothing to show.</Notice>
      )}
      {claim.numbers.length ? (
        <div className="subtle">
          Numbers in the quote: {claim.numbers.map((n) => n.text).join(", ")}
        </div>
      ) : null}
    </div>
  );
}
