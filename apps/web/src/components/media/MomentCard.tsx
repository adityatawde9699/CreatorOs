"use client";

import { Check, Play, Star } from "lucide-react";
import { useState } from "react";

import { TestStrip } from "@/components/ui";
import type { ClipOut, MomentOut } from "@/lib/api/types";
import { formatClock } from "@/lib/format";
import { bySignalOrder, CATEGORY_LABEL, CLIP_STATUS_LABEL, CLIP_STATUS_TONE, SIGNAL_LABEL } from "@/lib/moments";

type Status = ClipOut["status"];
const ACTIONS: [Status, string][] = [
  ["favourite", "Favourite"],
  ["approved", "Approve"],
  ["rejected", "Reject"],
];

/** One ranked moment: where it is, why it scored what it did, and what the user decided. */
export function MomentCard({
  moment,
  playing,
  canWrite,
  onSeek,
  onStatus,
  trimming,
  onTrim,
  rendering,
  onRender,
  selected,
  onSelect,
  children,
}: {
  moment: MomentOut;
  playing: boolean;
  canWrite: boolean;
  onSeek: (seconds: number) => void;
  onStatus: (clipId: string, status: Status) => Promise<void>;
  trimming: boolean;
  onTrim: () => void;
  rendering: boolean;
  onRender: () => void;
  selected: boolean;
  onSelect: (on: boolean) => void;
  children?: React.ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const clip = moment.clip;
  const start = clip?.start_seconds ?? moment.start_seconds;
  const end = clip?.end_seconds ?? moment.end_seconds;
  const length = end - start;
  const moved = clip && (clip.start_seconds !== moment.start_seconds || clip.end_seconds !== moment.end_seconds);
  const signals = bySignalOrder(Object.entries(moment.signals));

  async function set(status: Status) {
    if (!clip) return;
    setBusy(true);
    await onStatus(clip.id, clip.status === status ? "candidate" : status);
    setBusy(false);
  }

  return (
    <li
      className={`moment${playing ? " moment-playing" : ""}${clip?.status === "rejected" ? " moment-rejected" : ""}`}
      aria-label={`Moment ${moment.rank}`}
    >
      <div className="moment-head">
        <span className="moment-rank">#{moment.rank}</span>
        <button type="button" className="btn btn-sm" onClick={() => onSeek(start)}>
          <Play size={14} strokeWidth={1.75} aria-hidden /> {formatClock(start)}–{formatClock(end)}
        </button>
        <span className="subtle">
          {Math.round(length)} s
          {moved ? ` · ${clip.adjusted_at ? "adjusted" : "kept"}; detected as ${formatClock(moment.start_seconds)}–${formatClock(moment.end_seconds)}` : ""}
        </span>
        <span className="moment-meta">
          <span className="moment-score" title="Weighted sum of the signals below">
            <TestStrip
              value={moment.score}
              state={clip?.status === "rejected" ? "rejected" : playing ? "selected" : "done"}
            />
            <span>
              {Math.round(moment.score * 100)}
              <span className="subtle"> / 100</span>
            </span>
          </span>
          {clip ? (
            <span className={`badge ${CLIP_STATUS_TONE[clip.status] ?? ""}`}>{CLIP_STATUS_LABEL[clip.status]}</span>
          ) : null}
        </span>
      </div>
      {moment.title ? (
        <p className="moment-title">
          <strong>{moment.title}</strong>{" "}
          <span className="subtle">
            {moment.category ? `${CATEGORY_LABEL[moment.category] ?? moment.category} · ` : ""}AI estimate
          </span>
        </p>
      ) : null}
      <p className="moment-excerpt">{moment.excerpt}</p>
      <details>
        <summary>Why this moment</summary>
        <table className="signal-table">
          <thead>
            <tr>
              <th scope="col">Signal</th>
              <th scope="col" className="num">
                Value
              </th>
              <th scope="col" className="num">
                Weight
              </th>
              <th scope="col" className="num">
                Adds
              </th>
              <th scope="col">Because</th>
            </tr>
          </thead>
          <tbody>
            {signals.map(([name, s]) => (
              <tr key={name}>
                <td>{SIGNAL_LABEL[name] ?? name}</td>
                <td className="num">{s.value.toFixed(2)}</td>
                <td className="num">{s.weight.toFixed(2)}</td>
                <td className="num">{Math.round(s.contribution * 100)}</td>
                <td>{s.detail}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
      {canWrite && clip ? (
        <div className="row" role="group" aria-label={`Decide on moment ${moment.rank}`}>
          <label className="check" title="Select to merge with other clips">
            <input type="checkbox" checked={selected} onChange={(e) => onSelect(e.target.checked)} />
            <span className="visually-hidden">Select to merge</span>
          </label>
          <button type="button" className="btn btn-sm" aria-expanded={trimming} onClick={onTrim}>
            {trimming ? "Close trim" : "Trim"}
          </button>
          <button type="button" className="btn btn-sm" aria-expanded={rendering} onClick={onRender}>
            {rendering ? "Close render" : "Render vertical"}
          </button>
          {ACTIONS.map(([status, label]) => (
            <button
              key={status}
              type="button"
              className={`btn btn-sm${clip.status === status ? " btn-on" : ""}`}
              title={status === "favourite" ? label : undefined}
              aria-pressed={clip.status === status}
              disabled={busy}
              onClick={() => void set(status)}
            >
              {status === "favourite" ? (
                <>
                  <Star size={14} strokeWidth={1.75} fill={clip.status === status ? "currentColor" : "none"} aria-hidden />
                  <span className="visually-hidden">{label}</span>
                </>
              ) : (
                <>
                  {clip.status === status ? <Check size={14} strokeWidth={2} aria-hidden /> : null}
                  {label}
                </>
              )}
            </button>
          ))}
        </div>
      ) : null}
      {children}
    </li>
  );
}
