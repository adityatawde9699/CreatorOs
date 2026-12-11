"use client";

import { useMemo } from "react";

import { Notice } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { MediaStats } from "@/lib/api/types";
import { formatInt, formatUsd } from "@/lib/format";
import { useLoad } from "@/lib/useLoad";

function pct(x: number | null | undefined) {
  return x === null || x === undefined ? "not enough data" : `${(x * 100).toFixed(1)}%`;
}

function elapsed(seconds: number) {
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const m = Math.floor(seconds / 60);
  return m < 60 ? `${m} min ${Math.round(seconds % 60)} s` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

const ORDINAL: Record<string, string> = { "1": "1st", "3": "3rd", "5": "5th" };

/** How this item went through the pipeline: every number counted in code, each with its n. */
export function MediaStatsPanel({ mediaId }: { mediaId: string }) {
  const path = useMemo(() => ({ media_id: mediaId }), [mediaId]);
  const loaded = useLoad<MediaStats>(async () => {
    const { data } = await api.GET("/media/{media_id}/stats", { params: { path } });
    if (!data) throw new Error("Could not load the numbers for this item.");
    return data;
  }, `media-stats-${mediaId}`);
  const s = loaded.data;

  return (
    <section className="card stack" aria-label="Evaluation">
      <div className="row">
        <h2>Evaluation</h2>
        <button type="button" className="btn btn-sm" style={{ marginLeft: "auto" }} onClick={() => void loaded.reload()}>
          Refresh
        </button>
      </div>
      {loaded.error ? <Notice tone="error">{loaded.error}</Notice> : null}
      {s ? (
        <dl className="stats-list">
          <dt>Transcript errors against your corrections</dt>
          <dd>
            {s.transcript.edited_segments === 0 ? (
              "No segment corrected yet. Correct the transcript to measure its word error rate."
            ) : (
              <>
                Word error rate {pct(s.transcript.wer)} over {formatInt(s.transcript.reference_words)} words (
                {s.transcript.substitutions} substituted, {s.transcript.deletions} missed, {s.transcript.insertions}{" "}
                extra). Segments you haven&apos;t edited count as correct, so this is a full WER only once
                you&apos;ve checked the whole transcript. In the {s.transcript.edited_segments}{" "}
                {s.transcript.edited_segments === 1 ? "segment" : "segments"} you changed:{" "}
                {pct(s.transcript.edited_wer)} over {formatInt(s.transcript.edited_reference_words)} words.
                {s.transcript.untracked_edits > 0
                  ? ` ${s.transcript.untracked_edits} segments edited before this was tracked are left out.`
                  : ""}
              </>
            )}
          </dd>
          <dt>Clip decisions</dt>
          <dd>
            {s.clips.total === 0
              ? "No clips yet."
              : `${s.clips.by_status.approved ?? 0} approved, ${s.clips.by_status.rejected ?? 0} rejected, ${
                  s.clips.by_status.favourite ?? 0
                } favourite, ${s.clips.by_status.candidate ?? 0} undecided, of ${s.clips.total}. ${
                  s.clips.decided
                    ? `Acceptance ${pct(s.clips.acceptance_rate)} of ${s.clips.decided} approved or rejected.`
                    : "No clip approved or rejected yet."
                } ${s.clips.adjusted} trimmed or merged by you.`}
          </dd>
          <dt>Rendering</dt>
          <dd>
            {s.renders.ready === 0
              ? `No finished renders${s.renders.failed ? ` (${s.renders.failed} failed)` : ""}.`
              : `${s.renders.ready} renders, ${s.renders.output_seconds.toFixed(1)} s of output in ${s.renders.render_seconds.toFixed(1)} s: ${(
                  s.renders.seconds_per_output_minute ?? 0
                ).toFixed(1)} s of rendering per output minute.${s.renders.failed ? ` ${s.renders.failed} failed.` : ""}`}
          </dd>
          <dt>AI cost</dt>
          <dd>
            {formatUsd(String(s.cost.ai_cost_usd))} over {s.cost.ai_calls} {s.cost.ai_calls === 1 ? "call" : "calls"}
            {s.cost.unpriced_calls > 0 ? ` (${s.cost.unpriced_calls} without a price, e.g. local models)` : ""}
            {s.cost.per_approved_clip_usd != null
              ? `; ${formatUsd(String(s.cost.per_approved_clip_usd))} per approved clip`
              : ""}
            . Estimated from recorded usage.
          </dd>
          <dt>Time to approved clips</dt>
          <dd>
            {s.timing.approved === 0
              ? "No approved clips yet."
              : Object.entries(s.timing.to_approved_seconds ?? {})
                  .map(([n, secs]) => `${ORDINAL[n] ?? n}: ${elapsed(secs)}`)
                  .join(" · ") + " after the item was added."}
          </dd>
        </dl>
      ) : null}
    </section>
  );
}
