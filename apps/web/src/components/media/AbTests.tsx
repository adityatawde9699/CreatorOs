"use client";

import { useMemo, useState } from "react";

import { Notice } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { AbTestOut, ContentPackage } from "@/lib/api/types";
import { formatDay } from "@/lib/format";
import { useLoad } from "@/lib/useLoad";

const OUTCOME: Record<string, string> = {
  winner: "Winner",
  performed_same: "Performed same",
  inconclusive: "Inconclusive",
};
const KIND: Record<string, string> = { title: "Title", thumbnail: "Thumbnail", both: "Title and thumbnail" };

type Form = {
  id: string | null;
  kind: "title" | "thumbnail" | "both";
  packageIds: string[];
  started: string;
  ended: string;
  outcome: "" | "winner" | "performed_same" | "inconclusive";
  winner: string;
  shares: string[];
  notes: string;
};

const today = () => new Date().toISOString().slice(0, 10);

/** Tests run in YouTube Studio, recorded by hand: Studio picks the winner by watch time, and the
 * YouTube API doesn't expose tests. */
export function AbTests({ mediaId, packages, canWrite }: { mediaId: string; packages: ContentPackage[]; canWrite: boolean }) {
  const path = useMemo(() => ({ media_id: mediaId }), [mediaId]);
  const list = useLoad(async () => {
    const { data, error } = await api.GET("/media/{media_id}/ab-tests", { params: { path } });
    if (!data) throw new Error(errorMessage(error, "Could not load tests."));
    return data;
  }, `abtests-${mediaId}`);
  const [form, setForm] = useState<Form | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const tests = list.data?.tests ?? [];
  const set = (patch: Partial<Form>) => setForm((f) => (f ? { ...f, ...patch } : f));

  function edit(t: AbTestOut) {
    setForm({
      id: t.id,
      kind: t.kind,
      packageIds: t.variants.map((v) => v.package_id),
      started: t.started_on,
      ended: t.ended_on ?? "",
      outcome: t.outcome ?? "",
      winner: t.winner != null ? String(t.winner) : "",
      shares: t.watch_time_shares?.map(String) ?? t.variants.map(() => ""),
      notes: t.notes ?? "",
    });
  }

  async function save() {
    if (!form) return;
    setBusy(true);
    setError(null);
    const shares = form.shares.some((s) => s.trim()) ? form.shares.map(Number) : null;
    const body = {
      kind: form.kind,
      package_ids: form.packageIds,
      started_on: form.started,
      ended_on: form.ended || null,
      outcome: form.outcome || null,
      winner: form.outcome === "winner" && form.winner !== "" ? Number(form.winner) : null,
      watch_time_shares: form.outcome ? shares : null,
      notes: form.notes || null,
    };
    const res = form.id
      ? await api.PUT("/ab-tests/{test_id}", { params: { path: { test_id: form.id } }, body })
      : await api.POST("/media/{media_id}/ab-tests", { params: { path }, body });
    setBusy(false);
    if (res.error) setError(errorMessage(res.error, "Could not save."));
    else {
      setForm(null);
      await list.reload();
    }
  }

  const chosen = form ? form.packageIds.map((id) => packages.find((p) => p.id === id)).filter((p): p is ContentPackage => !!p) : [];

  return (
    <div className="stack" style={{ gap: 10 }}>
      <div className="row">
        <h3>A/B tests</h3>
        {canWrite && packages.length >= 2 && !form ? (
          <button
            type="button"
            className="btn btn-sm"
            style={{ marginLeft: "auto" }}
            onClick={() =>
              setForm({ id: null, kind: "title", packageIds: [], started: today(), ended: "", outcome: "", winner: "", shares: [], notes: "" })
            }
          >
            Record a test
          </button>
        ) : null}
      </div>
      <p className="subtle">
        Run tests in YouTube Studio (up to 3 titles or thumbnails, desktop only) and record them here. Studio picks the winner by watch time,
        not clicks, and the YouTube API doesn&apos;t expose tests, so results are entered by you.
      </p>
      {packages.length < 2 && !tests.length ? <p className="muted">Save two or more packages to record a test between them.</p> : null}
      {error && !form ? <Notice tone="error">{error}</Notice> : null}
      {form ? (
        <fieldset className="ab-form stack" disabled={busy}>
          <legend>{form.id ? "Update test" : "New test"}</legend>
          <div className="row" role="group" aria-label="What was tested">
            {(["title", "thumbnail", "both"] as const).map((k) => (
              <button key={k} type="button" className={`btn btn-sm${form.kind === k ? " btn-on" : ""}`} aria-pressed={form.kind === k} onClick={() => set({ kind: k })}>
                {KIND[k]}
              </button>
            ))}
          </div>
          <div className="field">
            <span className="label">Options, in the order you uploaded them to Studio (2 or 3)</span>
            {packages.map((p) => {
              const i = form.packageIds.indexOf(p.id);
              return (
                <label key={p.id} className="check">
                  <input
                    type="checkbox"
                    checked={i >= 0}
                    disabled={i < 0 && form.packageIds.length >= 3}
                    onChange={(e) =>
                      set({
                        packageIds: e.target.checked ? [...form.packageIds, p.id] : form.packageIds.filter((x) => x !== p.id),
                        shares: e.target.checked ? [...form.shares, ""] : form.shares.filter((_, j) => j !== i),
                      })
                    }
                  />
                  {i >= 0 ? <strong>{i + 1}.</strong> : null} {p.name}: {p.title}
                </label>
              );
            })}
          </div>
          <div className="row">
            <label className="field">
              <span className="label">Started</span>
              <input type="date" value={form.started} max={today()} onChange={(e) => set({ started: e.target.value })} />
            </label>
            <label className="field">
              <span className="label">Ended</span>
              <input type="date" value={form.ended} max={today()} onChange={(e) => set({ ended: e.target.value })} />
            </label>
            <label className="field">
              <span className="label">Outcome in Studio</span>
              <select value={form.outcome} onChange={(e) => set({ outcome: e.target.value as Form["outcome"] })}>
                <option value="">Still running</option>
                <option value="winner">Winner</option>
                <option value="performed_same">Performed same</option>
                <option value="inconclusive">Inconclusive</option>
              </select>
            </label>
            {form.outcome === "winner" ? (
              <label className="field">
                <span className="label">Winner</span>
                <select value={form.winner} onChange={(e) => set({ winner: e.target.value })}>
                  <option value="">Choose</option>
                  {chosen.map((p, i) => (
                    <option key={p.id} value={i}>
                      {i + 1}. {p.name}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
          </div>
          {form.outcome ? (
            <div className="field">
              <span className="label">Watch time share as Studio showed it (%, optional)</span>
              <div className="row">
                {chosen.map((p, i) => (
                  <label key={p.id} className="row" style={{ gap: 6 }}>
                    <span className="subtle">{i + 1}.</span>
                    <input
                      type="number"
                      min={0}
                      max={100}
                      step={0.1}
                      style={{ width: 90 }}
                      aria-label={`Watch time share of option ${i + 1}`}
                      value={form.shares[i] ?? ""}
                      onChange={(e) => set({ shares: form.shares.map((s, j) => (j === i ? e.target.value : s)) })}
                    />
                  </label>
                ))}
              </div>
            </div>
          ) : null}
          <label className="field">
            <span className="label">Notes</span>
            <input type="text" value={form.notes} maxLength={1000} onChange={(e) => set({ notes: e.target.value })} />
          </label>
          {error ? <Notice tone="error">{error}</Notice> : null}
          <div className="row">
            <button type="button" className="btn btn-primary" onClick={() => void save()}>
              Save test
            </button>
            <button type="button" className="btn" onClick={() => setForm(null)}>
              Cancel
            </button>
          </div>
        </fieldset>
      ) : null}
      {tests.length ? (
        <ul className="ab-list">
          {tests.map((t) => (
            <li key={t.id} className="ab-item">
              <div className="row">
                <strong>{KIND[t.kind]} test</strong>
                <span className="subtle">
                  {formatDay(t.started_on)}
                  {t.ended_on ? ` to ${formatDay(t.ended_on)}` : ""} · {t.days} day{t.days === 1 ? "" : "s"}
                  {!t.ended_on && t.days > (list.data?.max_days ?? 14) ? " (Studio aims to finish within 2 weeks)" : ""}
                </span>
                <span className={`badge ${t.outcome === "winner" ? "badge-ok" : t.outcome ? "" : "badge-run"}`}>
                  {t.outcome ? OUTCOME[t.outcome] : "Running"}
                </span>
                {canWrite ? (
                  <span className="row" style={{ marginLeft: "auto" }}>
                    <button type="button" className="btn btn-sm" onClick={() => edit(t)}>
                      {t.outcome ? "Edit" : "Record result"}
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm btn-ghost btn-danger"
                      onClick={() => void api.DELETE("/ab-tests/{test_id}", { params: { path: { test_id: t.id } } }).then(() => list.reload())}
                    >
                      Delete
                    </button>
                  </span>
                ) : null}
              </div>
              <ol className="ab-variants">
                {t.variants.map((v, i) => {
                  const share = t.watch_time_shares?.[i];
                  return (
                    <li key={v.package_id} className={t.winner === i ? "won" : undefined}>
                      <span className="ab-name">
                        {i + 1}. {v.title}
                        {t.winner === i ? <span className="badge badge-ok">Won</span> : null}
                      </span>
                      {share != null ? (
                        <span className="ab-share">
                          <span className="ab-track" aria-hidden>
                            <span className="ab-bar" style={{ width: `${share}%` }} />
                          </span>
                          <span className="mono">{share.toFixed(1)}%</span>
                        </span>
                      ) : null}
                    </li>
                  );
                })}
              </ol>
              {t.watch_time_shares ? <p className="subtle">Watch time share, entered by you from YouTube Studio.</p> : null}
              {t.notes ? <p className="subtle">{t.notes}</p> : null}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
