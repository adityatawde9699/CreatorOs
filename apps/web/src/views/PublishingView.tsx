"use client";

import { Check, ChevronLeft, ChevronRight, Lock, X } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { Notice, PageHeader } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { PublicationOut } from "@/lib/api/types";
import { formatDate } from "@/lib/format";
import { useLoad } from "@/lib/useLoad";

type State = PublicationOut["state"];

export const STATE_LABEL: Record<State, string> = {
  generated: "Draft",
  verified: "Verified",
  ready_for_review: "In review",
  approved: "Approved",
  uploaded_private: "Uploaded (private)",
  final_review: "Final review",
  published: "Published",
  failed: "Failed",
};
const STATE_TONE: Partial<Record<State, string>> = {
  verified: "badge-info",
  ready_for_review: "badge-run",
  approved: "badge-ok",
  published: "badge-ok",
  failed: "badge-danger",
};
const ACTION: Partial<Record<State, string>> = {
  verified: "Run checks",
  ready_for_review: "Send to review",
  approved: "Approve",
  generated: "Back to draft",
  uploaded_private: "Upload as private",
  final_review: "Final review",
  published: "Publish",
};
const ROAD: State[] = ["generated", "verified", "ready_for_review", "approved", "uploaded_private", "final_review", "published"];

function monthKey(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}
function localInput(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function Road({ state }: { state: State }) {
  const at = ROAD.indexOf(state);
  return (
    <ol className="road" aria-label={`Step ${at + 1} of ${ROAD.length}: ${STATE_LABEL[state]}`}>
      {ROAD.map((s, i) => (
        <li key={s} className={i < at ? "done" : i === at ? "here" : undefined} title={STATE_LABEL[s]} />
      ))}
    </ol>
  );
}

function Item({ p, canWrite, youtube, onChanged }: { p: PublicationOut; canWrite: boolean; youtube: boolean; onChanged: () => Promise<void> }) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function move(to: State) {
    setBusy(true);
    setError(null);
    const { error: err } = await api.POST("/publications/{publication_id}/transition", {
      params: { path: { publication_id: p.id } },
      body: { to },
    });
    if (err) setError(errorMessage(err, "Could not move it."));
    await onChanged();
    setBusy(false);
  }

  async function plan(value: string) {
    setError(null);
    const { error: err } = await api.PUT("/publications/{publication_id}", {
      params: { path: { publication_id: p.id } },
      body: { planned_at: value ? new Date(value).toISOString() : null },
    });
    if (err) setError(errorMessage(err, "Could not save the date."));
    await onChanged();
  }

  return (
    <li className="pub-item">
      <div className="row">
        <span className={`badge ${STATE_TONE[p.state] ?? ""}`}>{STATE_LABEL[p.state]}</span>
        <strong className="pub-title">{p.title}</strong>
      </div>
      <Road state={p.state} />
      <p className="subtle">
        <Link href={`/media/${p.asset_id}`}>{p.media_title}</Link> · package “{p.package_name}”
        {p.approved_at ? ` · approved ${formatDate(p.approved_at)}` : ""}
      </p>
      {p.checks.length && p.state !== "generated" ? (
        <ul className="pub-checks">
          {p.checks.map((c) => (
            <li key={String(c.id)} className={c.ok ? "ok" : c.blocking ? "bad" : "warn"}>
              {c.ok ? <Check size={14} strokeWidth={2} aria-label="Passes" /> : <X size={14} strokeWidth={2} aria-label="Fails" />} {String(c.detail)}
            </li>
          ))}
        </ul>
      ) : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      {canWrite ? (
        <div className="row">
          {p.next.map((to) => {
            const platform = p.platform_steps.includes(to) && !youtube;
            return (
              <button
                key={to}
                type="button"
                className={`btn btn-sm${to === "approved" ? " btn-primary" : to === "generated" ? " btn-ghost" : ""}`}
                disabled={busy || platform}
                title={platform ? "Needs the YouTube connection, which isn't set up yet" : undefined}
                onClick={() => void move(to)}
              >
                {platform ? <Lock size={13} strokeWidth={1.75} aria-hidden /> : null}
                {ACTION[to] ?? STATE_LABEL[to]}
              </button>
            );
          })}
          <label className="row pub-plan">
            <span className="subtle">Planned for</span>
            <input type="datetime-local" defaultValue={localInput(p.planned_at)} onBlur={(e) => void plan(e.target.value)} />
          </label>
        </div>
      ) : null}
      {p.next.some((s) => p.platform_steps.includes(s)) && !youtube ? (
        <p className="subtle">Uploading as private, the final review and publishing need the YouTube connection. Nothing is uploaded until then.</p>
      ) : null}
    </li>
  );
}

function Calendar({ month, items }: { month: Date; items: PublicationOut[] }) {
  const first = new Date(month.getFullYear(), month.getMonth(), 1);
  const days = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate();
  const lead = (first.getDay() + 6) % 7; // Monday first
  const cells = [...Array(lead).fill(null), ...Array.from({ length: days }, (_, i) => i + 1)];
  const byDay = new Map<number, PublicationOut[]>();
  for (const p of items) {
    if (!p.planned_at) continue;
    const d = new Date(p.planned_at);
    if (d.getMonth() !== month.getMonth() || d.getFullYear() !== month.getFullYear()) continue;
    byDay.set(d.getDate(), [...(byDay.get(d.getDate()) ?? []), p]);
  }
  const today = new Date();
  return (
    <div className="cal" role="grid" aria-label={month.toLocaleDateString(undefined, { month: "long", year: "numeric" })}>
      {["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d) => (
        <div key={d} className="cal-head" role="columnheader">
          {d}
        </div>
      ))}
      {cells.map((day, i) => (
        <div
          key={i}
          role="gridcell"
          className={`cal-cell${day === null ? " empty" : ""}${
            day && today.getDate() === day && today.getMonth() === month.getMonth() && today.getFullYear() === month.getFullYear() ? " today" : ""
          }`}
        >
          {day ? <span className="cal-day">{day}</span> : null}
          {day
            ? (byDay.get(day) ?? []).map((p) => (
                <span key={p.id} className={`cal-chip state-${p.state}`} title={`${STATE_LABEL[p.state]}: ${p.title}`}>
                  {new Date(p.planned_at as string).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })} {p.title}
                </span>
              ))
            : null}
        </div>
      ))}
    </div>
  );
}

export function PublishingView() {
  const { canWrite } = useAuth();
  const [month, setMonth] = useState(() => new Date(new Date().getFullYear(), new Date().getMonth(), 1));
  const key = monthKey(month);
  const list = useLoad(async () => {
    const { data, error } = await api.GET("/publications", { params: { query: { month: key } } });
    if (!data) throw new Error(errorMessage(error, "Could not load publishing."));
    return data;
  }, `publications-${key}`);
  const items = useMemo(() => list.data?.publications ?? [], [list.data]);
  const unplanned = items.filter((p) => !p.planned_at);
  const planned = items.filter((p) => p.planned_at);
  const shift = (n: number) => setMonth((m) => new Date(m.getFullYear(), m.getMonth() + n, 1));

  return (
    <div className="stack">
      <PageHeader
        title="Publishing"
        description="Packages on their way out: checked in code, reviewed and approved by a person. Nothing goes public without your explicit action, and uploads start private."
      />
      {list.error ? <Notice tone="error">{list.error}</Notice> : null}
      {list.data && !list.data.youtube_connected ? (
        <Notice tone="info">YouTube isn&apos;t connected yet, so items can be verified, reviewed, approved and planned, but not uploaded.</Notice>
      ) : null}
      <section className="card stack">
        <div className="card-header">
          <h2>{month.toLocaleDateString(undefined, { month: "long", year: "numeric" })}</h2>
          <div className="row">
            <button type="button" className="btn btn-sm" aria-label="Previous month" onClick={() => shift(-1)}>
              <ChevronLeft size={16} strokeWidth={1.75} aria-hidden />
            </button>
            <button type="button" className="btn btn-sm" onClick={() => setMonth(new Date(new Date().getFullYear(), new Date().getMonth(), 1))}>
              Today
            </button>
            <button type="button" className="btn btn-sm" aria-label="Next month" onClick={() => shift(1)}>
              <ChevronRight size={16} strokeWidth={1.75} aria-hidden />
            </button>
          </div>
        </div>
        <Calendar month={month} items={planned} />
        <p className="subtle">Planned dates are your plan. They become a YouTube schedule only once a video is uploaded with a publish time.</p>
      </section>
      {items.length ? (
        <section className="card stack">
          <h2>In the workflow</h2>
          <ul className="pub-list">
            {[...planned, ...unplanned].map((p) => (
              <Item key={p.id} p={p} canWrite={canWrite} youtube={list.data?.youtube_connected ?? false} onChanged={list.reload} />
            ))}
          </ul>
        </section>
      ) : (
        <p className="muted">Nothing in the workflow yet. On a video&apos;s page, save a package and choose “Start publishing”.</p>
      )}
    </div>
  );
}
