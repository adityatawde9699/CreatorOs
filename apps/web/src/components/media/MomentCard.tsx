"use client";

import { useState } from "react";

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
}: {
  moment: MomentOut;
  playing: boolean;
  canWrite: boolean;
  onSeek: (seconds: number) => void;
  onStatus: (clipId: string, status: Status) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const clip = moment.clip;
  const length = moment.end_seconds - moment.start_seconds;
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
        <button type="button" className="btn btn-sm" onClick={() => onSeek(moment.start_seconds)}>
          ▶ {formatClock(moment.start_seconds)}–{formatClock(moment.end_seconds)}
        </button>
        <span className="subtle">{Math.round(length)} s</span>
        <span className="moment-score" title="Weighted sum of the signals below">
          Score {Math.round(moment.score * 100)} / 100
        </span>
        {clip ? (
          <span className={`badge ${CLIP_STATUS_TONE[clip.status] ?? ""}`}>{CLIP_STATUS_LABEL[clip.status]}</span>
        ) : null}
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
          {ACTIONS.map(([status, label]) => (
            <button
              key={status}
              type="button"
              className={`btn btn-sm${clip.status === status ? " btn-primary" : ""}`}
              aria-pressed={clip.status === status}
              disabled={busy}
              onClick={() => void set(status)}
            >
              {label}
            </button>
          ))}
        </div>
      ) : null}
    </li>
  );
}
