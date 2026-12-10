"use client";

import { useEffect, useState } from "react";

import { CorrectionPanel } from "@/components/content/CorrectionPanel";
import { DraftReview, type SentenceRow } from "@/components/content/DraftReview";
import { useAuth } from "@/components/AuthContext";
import { Notice, Progress } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ContentOut, EvidenceOut, VerifiedClaimOut } from "@/lib/api/content-types";
import { formatInt } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";
import { must, useLoad } from "@/lib/useLoad";
import { CHECK_LABEL, SENTENCE_STATUS, VERDICT_LABEL, VERDICT_TONE, VERDICTS } from "@/lib/verification";

const ATTENTION = new Set(["partially_supported", "unable_to_verify", "unsupported", "contradicted"]);

/** Each factual claim in a draft, judged against its evidence, with the code checks shown. */
export function VerificationReport({
  projectId,
  item,
  onApplied,
}: {
  projectId: string;
  item: ContentOut;
  onApplied: (contentId: string) => Promise<void>;
}) {
  const { canWrite } = useAuth();
  const path = { project_id: projectId, content_id: item.id };
  const page = useLoad(
    async () =>
      must(
        await api.GET("/projects/{project_id}/contents/{content_id}/verifications", { params: { path } }),
        "verification",
      ),
    `verification-${item.id}`,
  );
  const run = page.data?.run ?? null;
  const running = run !== null && (run.status === "queued" || run.status === "running");
  const job = useJobStream(running ? run.job_id : null);
  const done = job !== null && TERMINAL.has(job.status);
  const reload = page.reload;
  useEffect(() => {
    if (done) void reload();
  }, [done, reload]);

  const [view, setView] = useState<"draft" | "list">("draft");
  const [fixKey, setFixKey] = useState(0);
  const [filter, setFilter] = useState<"attention" | "all" | string>("attention");
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function start() {
    setBusy(true);
    setError(null);
    const { data, error: err } = await api.POST("/projects/{project_id}/contents/{content_id}/verifications", {
      params: { path },
    });
    setBusy(false);
    if (!data) setError(errorMessage(err, "Could not start verification."));
    setSelected(null);
    await reload();
  }

  const model = page.data?.model;
  const claims = page.data?.claims ?? [];
  const shown = claims.filter((c) =>
    filter === "all" ? true : filter === "attention" ? ATTENTION.has(c.verdict) : c.verdict === filter,
  );
  const current = claims.find((c) => c.id === selected) ?? null;
  const body = item.body ?? "";

  return (
    <section className="card stack" aria-labelledby={`verify-${item.id}`}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <div>
          <h3 id={`verify-${item.id}`} style={{ fontSize: "1rem", margin: 0 }}>
            Verification
          </h3>
          <div className="subtle">
            Each factual claim is judged against its evidence by the model (AI verdict). Code checks numbers, units,
            years, scope and hedges, and can only make a verdict stricter.
          </div>
        </div>
        {canWrite && model && !running ? (
          <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void start()}>
            {run ? "Verify again" : "Verify claims"}
          </button>
        ) : null}
      </div>
      {canWrite && model && !run ? (
        <div className="subtle">
          Sends each sentence with its evidence (cited claims and their passages) to {model.provider_name} (
          {model.model}), billed by them.
        </div>
      ) : null}
      {!model && !run ? <Notice tone="info">Verification needs AI enabled and a language model.</Notice> : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      {page.error ? <Notice tone="error">{page.error}</Notice> : null}
      {running ? (
        <div className="row">
          <span className="subtle">{job?.step ?? "Waiting for a worker"}</span>
          <Progress value={job?.progress ?? 0} label="Verification progress" />
        </div>
      ) : null}
      {run?.status === "failed" ? <Notice tone="error">{run.error ?? "Verification failed."}</Notice> : null}
      {run && run.status === "ready" ? (
        <>
          <div className="subtle">
            {formatInt(claims.length)} claims in {formatInt(run.sentences_total)} sentences · {run.provider} {run.model}{" "}
            · {run.prompt_ref?.split(":")[0]}
            {run.overridden
              ? ` · ${formatInt(run.overridden)} ${run.overridden === 1 ? "verdict" : "verdicts"} made stricter by code checks`
              : ""}
            {run.search_mode === "fulltext" ? " · uncited sentences searched by keyword only" : ""}
          </div>
          <FlaggedSentences sentences={page.data?.sentences ?? []} body={body} />
          <div className="row" role="group" aria-label="View">
            <FilterButton active={view === "draft"} onClick={() => setView("draft")}>
              In the draft
            </FilterButton>
            <FilterButton active={view === "list"} onClick={() => setView("list")}>
              As a list of claims
            </FilterButton>
          </div>
          {view === "draft" ? (
            <DraftReview
              projectId={projectId}
              item={item}
              run={run}
              sentences={page.data?.sentences ?? []}
              claims={claims}
              renderClaim={(c) => <ClaimDetail claim={c} sentence={body.slice(c.sentence_start, c.sentence_end)} />}
              onChanged={reload}
              onNewVersion={onApplied}
              onRegenerating={() => setFixKey((k) => k + 1)}
            />
          ) : (
            <>
              <div
                className="row"
                role="group"
                aria-label="Filter claims by verdict"
                style={{ flexWrap: "wrap", gap: 6 }}
              >
                <FilterButton active={filter === "attention"} onClick={() => setFilter("attention")}>
                  Needs attention ({formatInt(claims.filter((c) => ATTENTION.has(c.verdict)).length)})
                </FilterButton>
                {VERDICTS.map((v) => (
                  <FilterButton key={v} active={filter === v} onClick={() => setFilter(v)}>
                    {VERDICT_LABEL[v]} ({formatInt(run.counts[v] ?? 0)})
                  </FilterButton>
                ))}
                <FilterButton active={filter === "all"} onClick={() => setFilter("all")}>
                  All ({formatInt(claims.length)})
                </FilterButton>
              </div>
              <div className="claims-grid">
                <ul className="verified-list" aria-label="Checked claims">
                  {shown.length === 0 ? <li className="muted">No claims with this verdict.</li> : null}
                  {shown.map((c) => (
                    <li key={c.id}>
                      <button
                        type="button"
                        className="verified-item"
                        aria-pressed={c.id === selected}
                        onClick={() => setSelected(c.id)}
                      >
                        <Verdict verdict={c.verdict} />
                        <span>{c.text}</span>
                        {c.judge_verdict && c.judge_verdict !== c.verdict ? (
                          <span className="subtle">
                            AI verdict was {VERDICT_LABEL[c.judge_verdict]}; a code check overrode it
                          </span>
                        ) : null}
                      </button>
                    </li>
                  ))}
                </ul>
                <aside className="claim-evidence card" aria-label="Claim evidence">
                  {current ? (
                    <ClaimDetail claim={current} sentence={body.slice(current.sentence_start, current.sentence_end)} />
                  ) : (
                    <p className="muted">Select a claim to see the verdict, the checks and the evidence.</p>
                  )}
                </aside>
              </div>
              <Unchecked sentences={page.data?.sentences ?? []} body={body} />
            </>
          )}
          <CorrectionPanel
            projectId={projectId}
            item={item}
            run={run}
            hasProblems={(run.counts.unsupported ?? 0) + (run.counts.contradicted ?? 0) + run.sentences_flagged > 0}
            onApplied={onApplied}
            refreshKey={fixKey}
          />
        </>
      ) : null}
    </section>
  );
}

function FilterButton({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      className={active ? "btn btn-sm btn-primary" : "btn btn-sm"}
      aria-pressed={active}
      onClick={onClick}
    >
      {children}
    </button>
  );
}

function Verdict({ verdict }: { verdict: string }) {
  const tone = VERDICT_TONE[verdict];
  return <span className={`badge${tone ? ` badge-${tone}` : ""}`}>{VERDICT_LABEL[verdict] ?? verdict}</span>;
}

function ClaimDetail({ claim, sentence }: { claim: VerifiedClaimOut; sentence: string }) {
  const cited = new Set(claim.evidence_ids);
  return (
    <div className="stack" style={{ gap: 10 }}>
      <div>
        <Verdict verdict={claim.verdict} /> <strong>{claim.text}</strong>
      </div>
      <div className="subtle">From: “{sentence}”</div>
      <div>
        <div className="subtle">
          AI verdict: {claim.judge_verdict ? VERDICT_LABEL[claim.judge_verdict] : "not asked (no evidence)"}
        </div>
        <div>{claim.rationale}</div>
      </div>
      {claim.checks.length ? (
        <ul className="check-list" aria-label="Code checks">
          {claim.checks.map((x, i) => (
            <li key={i}>
              <strong>{CHECK_LABEL[x.kind] ?? x.kind}</strong>: {x.detail}
              {x.effect !== "none" ? ` (at most ${VERDICT_LABEL[x.effect]})` : ""}
            </li>
          ))}
        </ul>
      ) : null}
      {claim.evidence.map((e) => (
        <Evidence key={e.id} e={e} cited={cited.has(e.id)} />
      ))}
    </div>
  );
}

function Evidence({ e, cited }: { e: EvidenceOut; cited: boolean }) {
  const at = e.quote ? e.context.indexOf(e.quote) : -1;
  return (
    <div className="stack" style={{ gap: 4 }}>
      <div className="subtle">
        [{e.id}] {e.kind === "claim" ? `Claim C${e.claim_number}` : "Passage found by search"} · {e.document_title}
        {e.page ? `, p. ${e.page}` : ""}
        {cited ? " · relied on by the AI verdict" : ""}
      </div>
      {e.statement ? <div>{e.statement}</div> : null}
      <blockquote className={`claim-quote${cited ? " claim-quote-ok" : ""}`}>
        {at >= 0 && e.quote ? (
          <>
            {e.context.slice(0, at)}
            <mark>{e.quote}</mark>
            {e.context.slice(at + e.quote.length)}
          </>
        ) : (
          e.context
        )}
      </blockquote>
    </div>
  );
}

/** Code checks on sentences as written: catches what splitting into claims paraphrased away. */
function FlaggedSentences({ sentences, body }: { sentences: SentenceRow[]; body: string }) {
  const flagged = sentences.filter((s) => s.checks?.length);
  if (!flagged.length) return null;
  return (
    <Notice tone="warn">
      <strong>
        {formatInt(flagged.length)} {flagged.length === 1 ? "sentence fails" : "sentences fail"} a code check as written
      </strong>
      <ul className="check-list" style={{ marginTop: 6 }} aria-label="Sentences flagged by code checks">
        {flagged.map((s) => (
          <li key={s.index}>
            “{body.slice(s.start, s.end)}”
            {s.checks?.map((x, i) => (
              <div key={i} className="subtle">
                {CHECK_LABEL[x.kind] ?? x.kind}: {x.detail}
              </div>
            ))}
          </li>
        ))}
      </ul>
    </Notice>
  );
}

function Unchecked({ sentences, body }: { sentences: SentenceRow[]; body: string }) {
  const skipped = sentences.filter((s) => s.status !== "checked");
  if (!skipped.length) return null;
  return (
    <details>
      <summary className="subtle">{formatInt(skipped.length)} sentences without checked claims</summary>
      <ul className="plain-list" style={{ marginTop: 8 }}>
        {skipped.map((s) => (
          <li key={s.index}>
            <span className="subtle">{SENTENCE_STATUS[s.status] ?? s.status}:</span> “{body.slice(s.start, s.end)}”
          </li>
        ))}
      </ul>
    </details>
  );
}
