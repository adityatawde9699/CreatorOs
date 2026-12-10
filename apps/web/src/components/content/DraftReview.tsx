"use client";

import { useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { Notice } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ContentOut, VerificationRunOut, VerifiedClaimOut } from "@/lib/api/content-types";
import { CHECK_LABEL, SENTENCE_STATUS, VERDICT_LABEL, VERDICT_TONE, VERDICTS } from "@/lib/verification";

export type SentenceRow = {
  index: number;
  start: number;
  end: number;
  status: string;
  checks?: { kind: string; detail: string; effect: string }[];
};

/** The worst final verdict among a sentence's claims, or a code check's, if any. */
function worst(claims: VerifiedClaimOut[], s: SentenceRow): string | null {
  const ranks = [
    ...claims.map((c) => VERDICTS.indexOf(c.verdict as (typeof VERDICTS)[number])),
    ...(s.checks ?? []).map((x) => VERDICTS.indexOf(x.effect as (typeof VERDICTS)[number])),
  ].filter((r) => r >= 0);
  return ranks.length ? VERDICTS[Math.max(...ranks)] : null;
}

/** The draft with each sentence marked by its verdict; select one to review, edit, remove or
 *  regenerate it. Edits are saved as a new version; nothing changes this one. */
export function DraftReview({
  projectId,
  item,
  run,
  sentences,
  claims,
  renderClaim,
  onChanged,
  onNewVersion,
  onRegenerating,
}: {
  projectId: string;
  item: ContentOut;
  run: VerificationRunOut;
  sentences: SentenceRow[];
  claims: VerifiedClaimOut[];
  renderClaim: (claim: VerifiedClaimOut) => React.ReactNode;
  onChanged: () => Promise<void>;
  onNewVersion: (contentId: string) => Promise<void>;
  onRegenerating: () => void;
}) {
  const body = item.body ?? "";
  const bySentence = new Map<number, VerifiedClaimOut[]>();
  for (const c of claims) bySentence.set(c.sentence_index, [...(bySentence.get(c.sentence_index) ?? []), c]);
  const [selected, setSelected] = useState<number | null>(null);
  const current = sentences.find((s) => s.index === selected) ?? null;

  // Paragraphs of the body, each with the sentences inside it.
  const blocks: { start: number; end: number }[] = [];
  const re = /\n{2,}|\n(?=#)|\n(?=\s*(?:[-*+]|\d+[.)])\s)/g;
  let last = 0;
  for (const m of body.matchAll(re)) {
    blocks.push({ start: last, end: m.index });
    last = m.index + m[0].length;
  }
  blocks.push({ start: last, end: body.length });

  return (
    <div className="claims-grid">
      <article className="generated draft-review" aria-label="Draft marked by verdict">
        {blocks.map((b, i) => {
          const text = body.slice(b.start, b.end);
          const heading = /^(#{1,6})\s+(.*)$/.exec(text);
          if (heading) return <h4 key={i}>{heading[2]}</h4>;
          const inside = sentences.filter((s) => s.start >= b.start && s.end <= b.end);
          const parts: React.ReactNode[] = [];
          let at = b.start;
          for (const s of inside) {
            if (s.start > at) parts.push(body.slice(at, s.start));
            const verdict = worst(bySentence.get(s.index) ?? [], s);
            const tone = verdict ? VERDICT_TONE[verdict] : undefined;
            parts.push(
              <button
                key={s.index}
                type="button"
                className={`sentence${tone ? ` sentence-${tone}` : ""}`}
                aria-pressed={s.index === selected}
                title={verdict ? VERDICT_LABEL[verdict] : (SENTENCE_STATUS[s.status] ?? s.status)}
                onClick={() => setSelected(s.index)}
              >
                {body.slice(s.start, s.end)}
              </button>,
            );
            at = s.end;
          }
          if (at < b.end) parts.push(body.slice(at, b.end));
          return <p key={i}>{parts}</p>;
        })}
      </article>
      <aside className="claim-evidence card" aria-label="Sentence review">
        {current ? (
          <SentencePanel
            key={current.index}
            projectId={projectId}
            item={item}
            run={run}
            sentence={current}
            text={body.slice(current.start, current.end)}
            claims={bySentence.get(current.index) ?? []}
            renderClaim={renderClaim}
            onChanged={onChanged}
            onNewVersion={onNewVersion}
            onRegenerating={onRegenerating}
          />
        ) : (
          <p className="muted">
            Select a sentence to see its claims and evidence, give your own verdict, or edit, remove or regenerate it.
          </p>
        )}
      </aside>
    </div>
  );
}

function SentencePanel({
  projectId,
  item,
  run,
  sentence,
  text,
  claims,
  renderClaim,
  onChanged,
  onNewVersion,
  onRegenerating,
}: {
  projectId: string;
  item: ContentOut;
  run: VerificationRunOut;
  sentence: SentenceRow;
  text: string;
  claims: VerifiedClaimOut[];
  renderClaim: (claim: VerifiedClaimOut) => React.ReactNode;
  onChanged: () => Promise<void>;
  onNewVersion: (contentId: string) => Promise<void>;
  onRegenerating: () => void;
}) {
  const { canWrite } = useAuth();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(text);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(replacement: string) {
    setBusy(true);
    setError(null);
    const { data, error: err } = await api.POST("/projects/{project_id}/contents/{content_id}/edits", {
      params: { path: { project_id: projectId, content_id: item.id } },
      body: { edits: [{ start: sentence.start, end: sentence.end, text: replacement }] },
    });
    setBusy(false);
    if (!data) {
      setError(errorMessage(err, "Could not save the change."));
      return;
    }
    await onNewVersion(data.id);
  }

  async function regenerate() {
    setBusy(true);
    setError(null);
    const { data, error: err } = await api.POST("/projects/{project_id}/contents/{content_id}/corrections", {
      params: { path: { project_id: projectId, content_id: item.id } },
      body: { verification_id: run.id, sentence_indices: [sentence.index] },
    });
    setBusy(false);
    if (!data) setError(errorMessage(err, "Could not start the rewrite."));
    else onRegenerating();
  }

  async function review(claim: VerifiedClaimOut, verdict: string | null) {
    setError(null);
    const { data, error: err } = await api.PUT(
      "/projects/{project_id}/verifications/{run_id}/claims/{claim_id}/review",
      {
        params: { path: { project_id: projectId, run_id: run.id, claim_id: claim.id } },
        body: { verdict: verdict as (typeof VERDICTS)[number] | null },
      },
    );
    if (!data) setError(errorMessage(err, "Could not save your verdict."));
    await onChanged();
  }

  return (
    <div className="stack" style={{ gap: 10 }}>
      <div>“{text}”</div>
      {sentence.checks?.length ? (
        <ul className="check-list" aria-label="Code checks on the sentence">
          {sentence.checks.map((x, i) => (
            <li key={i}>
              <strong>{CHECK_LABEL[x.kind] ?? x.kind}</strong>: {x.detail}
            </li>
          ))}
        </ul>
      ) : null}
      {claims.length === 0 ? (
        <div className="subtle">{SENTENCE_STATUS[sentence.status] ?? "No checked claims."}</div>
      ) : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      {canWrite ? (
        editing ? (
          <div className="stack" style={{ gap: 6 }}>
            <label className="subtle" htmlFor={`edit-${sentence.index}`}>
              Your version (keep citation markers such as [C4] next to what they support)
            </label>
            <textarea id={`edit-${sentence.index}`} rows={4} value={draft} onChange={(e) => setDraft(e.target.value)} />
            <div className="row">
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={busy || !draft.trim() || draft === text}
                onClick={() => void save(draft)}
              >
                Save as a new version
              </button>
              <button type="button" className="btn btn-sm" onClick={() => setEditing(false)}>
                Cancel
              </button>
            </div>
          </div>
        ) : (
          <div className="row" role="group" aria-label="Sentence actions">
            <button type="button" className="btn btn-sm" disabled={busy} onClick={() => setEditing(true)}>
              Edit
            </button>
            <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void save("")}>
              Remove
            </button>
            {sentence.status !== "question" ? (
              <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void regenerate()}>
                Regenerate from evidence
              </button>
            ) : null}
          </div>
        )
      ) : null}
      {canWrite ? (
        <span className="subtle">
          Edit and remove save a new version of the draft. Regenerate proposes a rewrite below, checked again, for you
          to accept.
        </span>
      ) : null}
      {claims.map((c) => (
        <div key={c.id} className="stack" style={{ gap: 6, borderTop: "1px solid var(--border)", paddingTop: 8 }}>
          {renderClaim(c)}
          {canWrite ? (
            <div className="row" role="group" aria-label="Your verdict" style={{ flexWrap: "wrap", gap: 6 }}>
              <span className="subtle">Your verdict:</span>
              {VERDICTS.map((v) => (
                <button
                  key={v}
                  type="button"
                  className={c.my_review === v ? "btn btn-sm btn-primary" : "btn btn-sm"}
                  aria-pressed={c.my_review === v}
                  onClick={() => void review(c, c.my_review === v ? null : v)}
                >
                  {v === c.verdict && c.my_review !== v ? `Accept: ${VERDICT_LABEL[v]}` : VERDICT_LABEL[v]}
                </button>
              ))}
              {c.reviews ? (
                <span className="subtle">
                  {c.reviews} {c.reviews === 1 ? "person has" : "people have"} reviewed this claim
                </span>
              ) : null}
            </div>
          ) : null}
        </div>
      ))}
    </div>
  );
}
