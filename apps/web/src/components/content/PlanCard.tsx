"use client";

import { useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { Notice, Progress } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { PlanOut, ProjectClaimOut, ProjectDetail } from "@/lib/api/content-types";
import { isRunning } from "@/lib/content";
import { useJobStream } from "@/lib/jobs";

type Draft = { heading: string; purpose: string; claims: string };

export function PlanCard({
  project,
  claims,
  onChanged,
}: {
  project: ProjectDetail;
  claims: ProjectClaimOut[];
  onChanged: () => Promise<void>;
}) {
  const { canWrite } = useAuth();
  const plan = project.plans[0] ?? null;
  const job = useJobStream(plan && isRunning(plan.status) ? plan.job_id : null);
  const [editing, setEditing] = useState<Draft[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const byNumber = new Map(claims.map((c) => [c.number, c]));

  async function generate() {
    setBusy(true);
    setError(null);
    const { data, error: err } = await api.POST("/projects/{project_id}/plans", {
      params: { path: { project_id: project.id } },
    });
    setBusy(false);
    if (!data) setError(errorMessage(err, "Could not start planning."));
    await onChanged();
  }

  async function save(draft: Draft[]) {
    setBusy(true);
    setError(null);
    const outline = draft.map((s) => ({
      heading: s.heading.trim(),
      purpose: s.purpose.trim(),
      claims: s.claims
        .split(/[\s,;]+/)
        .map((x) => Number(x.replace(/^C/i, "")))
        .filter((n) => Number.isInteger(n) && n > 0),
    }));
    const { data, error: err } = await api.POST("/projects/{project_id}/plans/edited", {
      params: { path: { project_id: project.id } },
      body: { outline },
    });
    setBusy(false);
    if (!data) {
      setError(errorMessage(err, "Could not save the plan."));
      return;
    }
    setEditing(null);
    await onChanged();
  }

  return (
    <section className="card stack" aria-labelledby="plan-heading">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <div>
          <h2 id="plan-heading" style={{ fontSize: "1.05rem", margin: 0 }}>
            Plan
          </h2>
          <div className="subtle">{plan ? describe(plan) : "Each section lists the claims it may use."}</div>
        </div>
        {canWrite && !editing ? (
          <div className="row">
            {plan?.status === "ready" ? (
              <button type="button" className="btn" onClick={() => setEditing(toDraft(plan))}>
                Edit plan
              </button>
            ) : project.claim_count > 0 && !isRunning(plan?.status) ? (
              <button
                type="button"
                className="btn"
                onClick={() => setEditing([{ heading: "", purpose: "", claims: "" }])}
              >
                Write plan
              </button>
            ) : null}
            {project.model && project.claim_count > 0 && !isRunning(plan?.status) ? (
              <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void generate()}>
                {plan ? "Plan again with AI" : "Plan with AI"}
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
      {canWrite && project.model && project.claim_count > 0 && !plan ? (
        <div className="subtle">
          Planning sends the {project.claim_count} numbered claims (not the sources) to {project.model.provider_name} (
          {project.model.model}), billed by them.
        </div>
      ) : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      {plan && isRunning(plan.status) ? (
        <div className="row">
          <span className="subtle">{job?.step ?? "Waiting for a worker"}</span>
          <Progress value={job?.progress ?? 0} label="Planning progress" />
        </div>
      ) : null}
      {plan?.status === "failed" ? <Notice tone="error">{plan.error ?? "Planning failed."}</Notice> : null}
      {plan?.problems.length ? (
        <Notice tone="warn">
          Corrected by the checks: {plan.problems.join(" ")}
        </Notice>
      ) : null}
      {editing ? (
        <Editor draft={editing} onChange={setEditing} onSave={() => void save(editing)} onCancel={() => setEditing(null)} busy={busy} />
      ) : plan?.status === "ready" ? (
        <ol className="plan-outline">
          {plan.outline.map((s, i) => (
            <li key={i}>
              <div style={{ fontWeight: 600 }}>{s.heading}</div>
              {s.purpose ? <div className="subtle">{s.purpose}</div> : null}
              <ul className="claim-chips" aria-label={`Claims for ${s.heading}`}>
                {s.claims.map((n) => (
                  <li key={n} title={byNumber.get(n)?.statement}>
                    C{n}
                    <span className="visually-hidden">: {byNumber.get(n)?.statement}</span>
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ol>
      ) : null}
    </section>
  );
}

function describe(plan: PlanOut): string {
  const by = plan.edited ? "edited by hand" : `${plan.provider ?? ""} ${plan.model ?? ""}`.trim();
  return `Version ${plan.version} · ${plan.outline.length} sections · ${by}`;
}

function toDraft(plan: PlanOut): Draft[] {
  return plan.outline.map((s) => ({
    heading: s.heading,
    purpose: s.purpose,
    claims: s.claims.map((n) => `C${n}`).join(", "),
  }));
}

function Editor({
  draft,
  onChange,
  onSave,
  onCancel,
  busy,
}: {
  draft: Draft[];
  onChange: (d: Draft[]) => void;
  onSave: () => void;
  onCancel: () => void;
  busy: boolean;
}) {
  const set = (i: number, patch: Partial<Draft>) => onChange(draft.map((s, j) => (j === i ? { ...s, ...patch } : s)));
  return (
    <div className="stack" style={{ gap: 12 }}>
      {draft.map((s, i) => (
        <fieldset key={i} className="plan-edit">
          <legend>Section {i + 1}</legend>
          <div className="field">
            <label htmlFor={`h-${i}`}>Heading</label>
            <input id={`h-${i}`} value={s.heading} maxLength={200} onChange={(e) => set(i, { heading: e.target.value })} />
          </div>
          <div className="field">
            <label htmlFor={`p-${i}`}>Purpose</label>
            <input id={`p-${i}`} value={s.purpose} maxLength={500} onChange={(e) => set(i, { purpose: e.target.value })} />
          </div>
          <div className="field">
            <label htmlFor={`c-${i}`}>Claims</label>
            <input id={`c-${i}`} value={s.claims} onChange={(e) => set(i, { claims: e.target.value })} />
            <span className="hint">Claim numbers, e.g. C1, C4</span>
          </div>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => onChange(draft.filter((_, j) => j !== i))}>
            Remove section
          </button>
        </fieldset>
      ))}
      <div className="row">
        <button
          type="button"
          className="btn"
          disabled={draft.length >= 12}
          onClick={() => onChange([...draft, { heading: "", purpose: "", claims: "" }])}
        >
          Add section
        </button>
        <button type="button" className="btn btn-primary" disabled={busy || draft.length === 0} onClick={onSave}>
          Save as new version
        </button>
        <button type="button" className="btn btn-ghost" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}
