"use client";

import { ChevronLeft, ChevronRight, Play } from "lucide-react";
import { useMemo, useState } from "react";

import { ZoomWave } from "@/components/media/ZoomWave";
import { Notice } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { ClipOut } from "@/lib/api/types";
import { fromWords, lengthProblem, nearest, snap, type Snapped, type TimedWord } from "@/lib/clips";
import { formatClock } from "@/lib/format";
import type { Waveform as Peaks } from "@/lib/media";
import { useLoad } from "@/lib/useLoad";

const CONTEXT_SECONDS = 10;

function clock(seconds: number) {
  return formatClock(seconds, true);
}

/** Trim a clip: drag its edges on a zoomed waveform or step them word by word. Edges always
 * land on word boundaries, exactly as the server will save them. */
export function ClipTrimmer({
  mediaId,
  clip,
  peaks,
  duration,
  time,
  onSeek,
  onPlayRange,
  onSave,
  onClose,
}: {
  mediaId: string;
  clip: ClipOut;
  peaks: Peaks | null;
  duration: number;
  time: number;
  onSeek: (seconds: number) => void;
  onPlayRange: (start: number, end: number) => void;
  onSave: (start: number, end: number) => Promise<string | null>;
  onClose: () => void;
}) {
  const loaded = useLoad<TimedWord[]>(async () => {
    const { data } = await api.GET("/media/{media_id}/transcript", { params: { path: { media_id: mediaId } } });
    if (!data) throw new Error("Could not load the transcript's word timings.");
    return data.segments.flatMap((s) => s.words.map((w) => ({ w: w.w, s: w.s, e: w.e })));
  }, `words-${mediaId}`);
  const words = useMemo(() => loaded.data ?? [], [loaded.data]);
  const ready = words.length > 0;
  const [span, setSpan] = useState<Snapped | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const current: Snapped = span ?? snap(words, clip.start_seconds, clip.end_seconds, duration);
  const view = useMemo(
    () => ({
      from: Math.max(0, clip.start_seconds - CONTEXT_SECONDS),
      to: Math.min(duration || clip.end_seconds + CONTEXT_SECONDS, clip.end_seconds + CONTEXT_SECONDS),
    }),
    [clip.start_seconds, clip.end_seconds, duration],
  );
  // Widen the view when an edge is dragged or stepped past it.
  const from = Math.max(0, Math.min(view.from, current.start - 2));
  const to = Math.min(duration || Infinity, Math.max(view.to, current.end + 2));

  function setEdge(edge: "start" | "end", seconds: number) {
    if (!words.length) return;
    if (edge === "start") {
      const first = Math.min(
        nearest(
          words.map((w) => w.s),
          seconds,
        ),
        current.last,
      );
      setSpan(fromWords(words, first, current.last, duration));
    } else {
      const last = Math.max(
        nearest(
          words.map((w) => w.e),
          seconds,
        ),
        current.first,
      );
      setSpan(fromWords(words, current.first, last, duration));
    }
  }

  function step(edge: "start" | "end", by: number) {
    if (!words.length) return;
    if (edge === "start") {
      const first = Math.max(0, Math.min(current.first + by, current.last));
      setSpan(fromWords(words, first, current.last, duration));
    } else {
      const last = Math.min(words.length - 1, Math.max(current.last + by, current.first));
      setSpan(fromWords(words, current.first, last, duration));
    }
  }

  async function save() {
    setBusy(true);
    setError(await onSave(current.start, current.end));
    setBusy(false);
  }

  const problem = lengthProblem(current.start, current.end);
  const changed = current.start !== clip.start_seconds || current.end !== clip.end_seconds;
  const inside = current.first >= 0 ? words.slice(current.first, current.last + 1) : [];
  const preview =
    inside.length > 24
      ? `${inside
          .slice(0, 12)
          .map((w) => w.w)
          .join(" ")} … ${inside
          .slice(-12)
          .map((w) => w.w)
          .join(" ")}`
      : inside.map((w) => w.w).join(" ");

  return (
    <div className="trimmer stack" role="group" aria-label="Trim clip">
      {loaded.error ? <Notice tone="error">{loaded.error}</Notice> : null}
      {!loaded.data && !loaded.error ? <p className="muted">Loading word timings…</p> : null}
      <ZoomWave
        peaks={peaks}
        from={from}
        to={to}
        start={current.start}
        end={current.end}
        time={time}
        words={words}
        onDrag={setEdge}
        onSeek={onSeek}
      />
      <div className="row trimmer-controls">
        <span className="row" role="group" aria-label="Start">
          <strong>Start {clock(current.start)}</strong>
          <button type="button" className="btn btn-sm" disabled={!ready} onClick={() => step("start", -1)} aria-label="Start one word earlier">
            <ChevronLeft size={14} strokeWidth={1.75} aria-hidden /> word
          </button>
          <button type="button" className="btn btn-sm" disabled={!ready} onClick={() => step("start", 1)} aria-label="Start one word later">
            word <ChevronRight size={14} strokeWidth={1.75} aria-hidden />
          </button>
          <button type="button" className="btn btn-sm btn-ghost" disabled={!ready} onClick={() => setEdge("start", time)}>
            Start at playhead
          </button>
        </span>
        <span className="row" role="group" aria-label="End">
          <strong>End {clock(current.end)}</strong>
          <button type="button" className="btn btn-sm" disabled={!ready} onClick={() => step("end", -1)} aria-label="End one word earlier">
            <ChevronLeft size={14} strokeWidth={1.75} aria-hidden /> word
          </button>
          <button type="button" className="btn btn-sm" disabled={!ready} onClick={() => step("end", 1)} aria-label="End one word later">
            word <ChevronRight size={14} strokeWidth={1.75} aria-hidden />
          </button>
          <button type="button" className="btn btn-sm btn-ghost" disabled={!ready} onClick={() => setEdge("end", time)}>
            End at playhead
          </button>
        </span>
      </div>
      <p className="trimmer-words">
        <span className="subtle">{(current.end - current.start).toFixed(1)} s · </span>
        {preview || <span className="muted">No words in this span.</span>}
      </p>
      {problem ? <Notice tone="warn">{problem}</Notice> : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      <div className="row">
        <button type="button" className="btn" onClick={() => onPlayRange(current.start, current.end)}>
          <Play size={14} strokeWidth={1.75} aria-hidden /> Play clip
        </button>
        <button type="button" className="btn btn-primary" disabled={busy || !ready || !!problem || !changed} onClick={() => void save()}>
          Save trim
        </button>
        <button type="button" className="btn btn-ghost" disabled={!span} onClick={() => setSpan(null)}>
          Undo changes
        </button>
        <button type="button" className="btn btn-ghost" onClick={onClose}>
          Close
        </button>
      </div>
    </div>
  );
}
