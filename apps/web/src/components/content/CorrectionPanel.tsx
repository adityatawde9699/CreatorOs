"use client";

import { useEffect, useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { Notice, Progress } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ContentOut, ProposalOut, VerificationRunOut } from "@/lib/api/content-types";
import { diffWords, overlap } from "@/lib/diff";
import { formatInt } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";
import { must, useLoad } from "@/lib/useLoad";
import { VERDICT_LABEL } from "@/lib/verification";

/** Proposed fixes for a verification's failing sentences. Each is accepted or rejected by a
 *  person; applying writes a new version of the draft and leaves this one unchanged. */
export function CorrectionPanel({
  projectId,
  item,
  run,
  hasProblems,
  onApplied,
  refreshKey = 0,
}: {
  projectId: string;
  item: ContentOut;
  run: VerificationRunOut;
  hasProblems: boolean;
  onApplied: (contentId: string) => Promise<void>;
  refreshKey?: number;
}) {
  const { canWrite } = useAuth();
  const path = { project_id: projectId, content_id: item.id };
  const page = useLoad(
    async () =>
      must(
        await api.GET("/projects/{project_id}/contents/{content_id}/corrections", { params: { path } }),
        "corrections",
      ),
    `corrections-${item.id}-${refreshKey}`,
  );
  const latest = page.data?.correction ?? null;
  const fix = latest && latest.verification_id === run.id ? latest : null;
  const running = fix !== null && (fix.status === "queued" || fix.status === "running");
  const job = useJobStream(running ? fix.job_id : null);
  const done = job !== null && TERMINAL.has(job.status);
  const reload = page.reload;
  useEffect(() => {
    if (done) void reload();
  }, [done, reload]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function start() {
    setBusy(true);
    setError(null);
    const { data, error: err } = await api.POST("/projects/{project_id}/contents/{content_id}/corrections", {
      params: { path },
      body: { verification_id: run.id },
    });
    setBusy(false);
    if (!data) setError(errorMessage(err, "Could not start corrections."));
    await reload();
  }

  async function decide(p: ProposalOut, decision: "accepted" | "rejected" | "pending") {
    if (!fix) return;
    setError(null);
    const { data, error: err } = await api.PATCH(
      "/projects/{project_id}/corrections/{correction_id}/proposals/{proposal_id}",
      {
        params: {
          path: {
            project_id: projectId,
            correction_id: fix.id,
            proposal_id: p.id,
          },
        },
        body: { decision },
      },
    );
    if (!data) setError(errorMessage(err, "Could not save the decision."));
    await reload();
  }

  async function apply() {
    if (!fix) return;
    setBusy(true);
    setError(null);
    const { data, error: err } = await api.POST("/projects/{project_id}/corrections/{correction_id}/apply", {
      params: { path: { project_id: projectId, correction_id: fix.id } },
    });
    setBusy(false);
    if (!data) {
      setError(errorMessage(err, "Could not apply the corrections."));
      return;
    }
    await reload();
    await onApplied(data.id);
  }

  const proposals = page.data?.proposals ?? [];
  const accepted = proposals.filter((p) => p.decision === "accepted").length;
  const applied = fix?.applied_content_id ?? null;
  const model = run.model ? `${run.provider ?? ""} ${run.model}`.trim() : "the workspace's model";

  if (!fix && !hasProblems) return null;
  const chosen = fix?.sentence_indices ? fix.sentence_indices.length : null;
  return (
    <div className="stack" style={{ gap: 10 }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h4 style={{ margin: 0, fontSize: "0.95rem" }}>
          {chosen ? `Rewrite of ${chosen === 1 ? "a chosen sentence" : `${chosen} chosen sentences`}` : "Corrections"}
        </h4>
        {canWrite && !fix && !running ? (
          <button type="button" className="btn" disabled={busy} onClick={() => void start()}>
            Propose corrections
          </button>
        ) : null}
      </div>
      {!fix ? (
        <div className="subtle">
          Rewrites each unsupported or contradicted sentence from its own evidence and checks the rewrite again (at most
          two tries), using {model}, billed by the provider. You accept or reject every change; nothing is applied on
          its own.
        </div>
      ) : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      {page.error ? <Notice tone="error">{page.error}</Notice> : null}
      {running ? (
        <div className="row">
          <span className="subtle">{job?.step ?? "Waiting for a worker"}</span>
          <Progress value={job?.progress ?? 0} label="Correction progress" />
        </div>
      ) : null}
      {fix?.status === "failed" ? <Notice tone="error">{fix.error ?? "Corrections failed."}</Notice> : null}
      {fix?.status === "ready" ? (
        <>
          {applied ? (
            <Notice tone="ok">
              Applied as a new version of this draft.{" "}
              <button type="button" className="btn btn-sm" onClick={() => void onApplied(applied)}>
                Open it
              </button>
            </Notice>
          ) : null}
          <ol className="proposal-list" aria-label="Proposed corrections">
            {proposals.map((p) => (
              <Proposal key={p.id} p={p} locked={!canWrite || applied !== null} onDecide={(d) => void decide(p, d)} />
            ))}
          </ol>
          {canWrite && !applied ? (
            <div className="row">
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy || accepted === 0}
                onClick={() => void apply()}
              >
                Apply {formatInt(accepted)} accepted {accepted === 1 ? "change" : "changes"} as a new version
              </button>
              <span className="subtle">This version stays as it is.</span>
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );
}

function Proposal({
  p,
  locked,
  onDecide,
}: {
  p: ProposalOut;
  locked: boolean;
  onDecide: (decision: "accepted" | "rejected" | "pending") => void;
}) {
  return (
    <li className="proposal">
      <div className="diff" aria-label={p.action === "remove" ? "Proposed removal" : "Proposed rewrite"}>
        <Diff action={p.action} before={p.original} after={p.proposed} />
      </div>
      <div className="subtle">
        {p.action === "remove" ? "Remove this sentence. " : ""}
        {p.explanation}
      </div>
      <details>
        <summary className="subtle">
          Why: {p.problems.map((x) => `${x.text} (${VERDICT_LABEL[String(x.verdict)] ?? x.verdict})`).join("; ")}
        </summary>
        <ul className="check-list" style={{ marginTop: 6 }}>
          {p.attempts.map((a, i) => (
            <li key={i}>
              Attempt {i + 1}:{" "}
              {a.error ? (
                <span>the model&apos;s answer could not be read</span>
              ) : (
                <>
                  “{String(a.sentence)}” — {a.passed ? "passed re-verification" : "failed re-verification"}
                  {Array.isArray(a.problems) && a.problems.length
                    ? `: ${(a.problems as { text: string; verdict: string }[])
                        .map((x) => `${x.text} (${VERDICT_LABEL[x.verdict] ?? x.verdict})`)
                        .join("; ")}`
                    : ""}
                </>
              )}
            </li>
          ))}
        </ul>
      </details>
      <div className="row" role="group" aria-label="Decision">
        {(["accepted", "rejected"] as const).map((d) => (
          <button
            key={d}
            type="button"
            className={p.decision === d ? "btn btn-sm btn-primary" : "btn btn-sm"}
            aria-pressed={p.decision === d}
            disabled={locked}
            onClick={() => onDecide(p.decision === d ? "pending" : d)}
          >
            {d === "accepted" ? "Accept" : "Reject"}
          </button>
        ))}
      </div>
    </li>
  );
}

/** Inline word diff for small edits; for rewrites that share little, old then new. */
function Diff({ action, before, after }: { action: string; before: string; after: string }) {
  if (action === "remove") return <del>{before}</del>;
  const parts = diffWords(before, after);
  if (overlap(parts) < 0.5) {
    return (
      <>
        <div>
          <del>{before}</del>
        </div>
        <div>
          <ins>{after}</ins>
        </div>
      </>
    );
  }
  return parts.map((part, i) =>
    part.kind === "same" ? (
      <span key={i}>{part.text}</span>
    ) : part.kind === "removed" ? (
      <del key={i}>{part.text}</del>
    ) : (
      <ins key={i}>{part.text}</ins>
    ),
  );
}
