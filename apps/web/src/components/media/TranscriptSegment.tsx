"use client";

import { useState } from "react";

import type { SegmentOut } from "@/lib/api/types";
import { formatClock } from "@/lib/format";

const UNSURE = 0.5; // words the model was less sure of are marked for review

/** One segment: click a word to jump to it; edit the words or speaker in place. */
export function TranscriptSegmentRow({
  seg,
  active,
  time,
  canEdit,
  onSeek,
  onSave,
}: {
  seg: SegmentOut;
  active: boolean;
  time: number;
  canEdit: boolean;
  onSeek: (seconds: number) => void;
  onSave: (text: string, speaker: string | null) => Promise<string | null>;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(seg.text);
  const [speaker, setSpeaker] = useState(seg.speaker ?? "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function save() {
    setBusy(true);
    const err = await onSave(text, speaker.trim() || null);
    setBusy(false);
    setError(err);
    if (!err) setEditing(false);
  }

  return (
    <li className={`segment${active ? " segment-active" : ""}`} data-ordinal={seg.ordinal}>
      <button type="button" className="segment-time" onClick={() => onSeek(seg.start_seconds)}>
        {formatClock(seg.start_seconds)}
      </button>
      <div className="segment-body">
        {editing ? (
          <div className="stack" style={{ gap: 6 }}>
            <label className="visually-hidden" htmlFor={`speaker-${seg.id}`}>
              Speaker
            </label>
            <input
              id={`speaker-${seg.id}`}
              type="text"
              placeholder="Speaker (optional)"
              maxLength={64}
              value={speaker}
              onChange={(e) => setSpeaker(e.target.value)}
              style={{ maxWidth: 220 }}
            />
            <label className="visually-hidden" htmlFor={`text-${seg.id}`}>
              Words
            </label>
            <textarea id={`text-${seg.id}`} rows={3} value={text} onChange={(e) => setText(e.target.value)} />
            {error ? <span className="text-danger subtle">{error}</span> : null}
            <div className="row">
              <button type="button" className="btn btn-sm btn-primary" disabled={busy} onClick={() => void save()}>
                Save
              </button>
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={() => {
                  setEditing(false);
                  setText(seg.text);
                  setSpeaker(seg.speaker ?? "");
                  setError(null);
                }}
              >
                Cancel
              </button>
              <span className="subtle">Unchanged words keep their timing.</span>
            </div>
          </div>
        ) : (
          <p className="segment-text">
            {seg.speaker ? <strong className="segment-speaker">{seg.speaker}: </strong> : null}
            {seg.words.map((w, i) => (
              <span key={i}>
                <span
                  className={[
                    "word",
                    active && time >= w.s && time < w.e ? "word-now" : "",
                    w.p !== null && w.p !== undefined && w.p < UNSURE ? "word-unsure" : "",
                    w.x ? "word-edited" : "",
                  ].join(" ")}
                  title={`${formatClock(w.s, true)}${w.p != null ? ` · confidence ${Math.round(w.p * 100)}%` : ""}${w.x ? " · edited" : ""}`}
                  onClick={() => onSeek(w.s)}
                >
                  {w.w}
                </span>{" "}
              </span>
            ))}
          </p>
        )}
      </div>
      {canEdit && !editing ? (
        <button type="button" className="btn btn-sm btn-ghost segment-edit" onClick={() => setEditing(true)}>
          Edit
        </button>
      ) : null}
    </li>
  );
}
