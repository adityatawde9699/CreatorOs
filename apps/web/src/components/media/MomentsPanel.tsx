"use client";

import { Play } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { ClipRenders } from "@/components/media/ClipRenders";
import { ClipTrimmer } from "@/components/media/ClipTrimmer";
import { MomentCard } from "@/components/media/MomentCard";
import { Notice, Progress, StatusBadge } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ClipOut, DetectionSettings, MomentsPage } from "@/lib/api/types";
import { formatClock, formatDate, formatInt } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";
import { mediaStatusLabel, type Waveform as Peaks } from "@/lib/media";
import { bySignalOrder, CLIP_STATUS_LABEL, SIGNAL_LABEL } from "@/lib/moments";
import { useLoad } from "@/lib/useLoad";

type Weights = NonNullable<DetectionSettings["weights"]>;
const DEFAULT_WEIGHTS: Weights = { content: 0.35, qa: 0.15, emphasis: 0.1, energy: 0.1, topic: 0.1, keywords: 0.2 };

/** Find, rank and explain clip-worthy moments; favourite, approve or reject each one. */
export function MomentsPanel({
  mediaId,
  time,
  canWrite,
  onSeek,
  onPlayRange,
  peaks,
  duration,
  isVideo,
  onRendersChanged,
}: {
  mediaId: string;
  time: number;
  canWrite: boolean;
  onSeek: (seconds: number) => void;
  onPlayRange: (start: number, end: number) => void;
  peaks: Peaks | null;
  duration: number;
  isVideo: boolean;
  onRendersChanged?: () => void;
}) {
  const path = useMemo(() => ({ media_id: mediaId }), [mediaId]);
  const loaded = useLoad<MomentsPage | null>(async () => {
    const { data, response } = await api.GET("/media/{media_id}/moments", { params: { path } });
    if (data) return data;
    if (response.status === 404) return null;
    throw new Error("Could not load the moments.");
  }, `moments-${mediaId}`);
  const page = loaded.data;
  const load = loaded.reload;
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState<DetectionSettings | null>(null);
  const [keywords, setKeywords] = useState<string | null>(null);
  const [hideRejected, setHideRejected] = useState(false);
  const [trimming, setTrimming] = useState<string | null>(null);
  const [rendering, setRendering] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const running = page && (page.status === "queued" || page.status === "running");
  const job = useJobStream(running ? page.job_id : null);
  useEffect(() => {
    if (job && TERMINAL.has(job.status)) void load();
  }, [job, load]);

  const settings: DetectionSettings = draft ?? page?.settings ?? {};
  const weights: Weights = { ...DEFAULT_WEIGHTS, ...settings.weights };
  const keywordText = keywords ?? (settings.keywords ?? []).join(", ");
  const update = (patch: Partial<DetectionSettings>) => setDraft({ ...settings, ...patch });

  async function detect(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    const body: DetectionSettings = {
      ...settings,
      weights,
      keywords: keywordText
        .split(",")
        .map((k) => k.trim())
        .filter(Boolean),
    };
    const { data, error: err } = await api.POST("/media/{media_id}/moments", { params: { path }, body });
    if (!data) {
      setError(errorMessage(err, "Could not start moment detection."));
      return;
    }
    setDraft(null);
    setKeywords(null);
    await load();
  }

  async function setStatus(clipId: string, status: ClipOut["status"]) {
    setError(null);
    const { data, error: err } = await api.PATCH("/clips/{clip_id}", {
      params: { path: { clip_id: clipId } },
      body: { status },
    });
    if (!data) setError(errorMessage(err, "Could not update the clip."));
    await load();
  }

  async function trim(clipId: string, start: number, end: number): Promise<string | null> {
    const { data, error: err } = await api.PATCH("/clips/{clip_id}", {
      params: { path: { clip_id: clipId } },
      body: { start_seconds: start, end_seconds: end },
    });
    if (!data) return errorMessage(err, "Could not trim the clip.");
    await load();
    setTrimming(null);
    return null;
  }

  async function mergeSelected() {
    setError(null);
    const { data, error: err } = await api.POST("/clips/merge", { body: { clip_ids: [...selected] } });
    if (!data) {
      setError(errorMessage(err, "Could not merge the clips."));
      return;
    }
    setSelected(new Set());
    await load();
  }

  function select(clipId: string, on: boolean) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (on) next.add(clipId);
      else next.delete(clipId);
      return next;
    });
  }

  const moments = page?.status === "ready" ? page.moments : [];
  const shown = hideRejected ? moments.filter((m) => m.clip?.status !== "rejected") : moments;
  const counts = moments.reduce<Record<string, number>>((acc, m) => {
    const s = m.clip?.status ?? "candidate";
    acc[s] = (acc[s] ?? 0) + 1;
    return acc;
  }, {});

  const form = canWrite ? (
    <form className="stack" method="post" onSubmit={detect} aria-label="Moment detection settings">
      <div className="row" style={{ alignItems: "flex-end" }}>
        <div className="field">
          <label htmlFor="mom-min">Shortest (s)</label>
          <input
            id="mom-min"
            type="number"
            min={5}
            max={300}
            value={settings.min_seconds ?? 15}
            onChange={(e) => update({ min_seconds: Number(e.target.value) })}
            style={{ width: 90 }}
          />
        </div>
        <div className="field">
          <label htmlFor="mom-max">Longest (s)</label>
          <input
            id="mom-max"
            type="number"
            min={10}
            max={600}
            value={settings.max_seconds ?? 60}
            onChange={(e) => update({ max_seconds: Number(e.target.value) })}
            style={{ width: 90 }}
          />
        </div>
        <div className="field">
          <label htmlFor="mom-count">How many</label>
          <input
            id="mom-count"
            type="number"
            min={1}
            max={50}
            value={settings.max_moments ?? 15}
            onChange={(e) => update({ max_moments: Number(e.target.value) })}
            style={{ width: 80 }}
          />
        </div>
        <div className="field" style={{ flex: 1, minWidth: 200 }}>
          <label htmlFor="mom-keywords">Keywords (comma-separated, optional)</label>
          <input
            id="mom-keywords"
            type="text"
            value={keywordText}
            onChange={(e) => setKeywords(e.target.value)}
            placeholder="e.g. heat island, trees"
          />
        </div>
      </div>
      <label className="check">
        <input
          type="checkbox"
          checked={settings.use_ai ?? true}
          onChange={(e) => update({ use_ai: e.target.checked })}
        />
        Rank content with the workspace’s language model and find topic changes with its embedding model
      </label>
      <details>
        <summary>Signal weights and loudness</summary>
        <div className="row" style={{ alignItems: "flex-end", marginTop: 8 }}>
          {(Object.keys(DEFAULT_WEIGHTS) as (keyof Weights)[]).map((k) => (
            <div className="field" key={k}>
              <label htmlFor={`w-${k}`}>{SIGNAL_LABEL[k]}</label>
              <input
                id={`w-${k}`}
                type="number"
                min={0}
                max={1}
                step={0.05}
                value={weights[k]}
                onChange={(e) => update({ weights: { ...weights, [k]: Number(e.target.value) } })}
                style={{ width: 90 }}
              />
            </div>
          ))}
          <div className="field">
            <label htmlFor="mom-db">Full-strength spike (dB)</label>
            <input
              id="mom-db"
              type="number"
              min={3}
              max={30}
              value={settings.energy_threshold_db ?? 13}
              onChange={(e) => update({ energy_threshold_db: Number(e.target.value) })}
              style={{ width: 90 }}
            />
          </div>
          <div className="field">
            <label htmlFor="mom-setup">Setup before a spike (s)</label>
            <input
              id="mom-setup"
              type="number"
              min={0}
              max={15}
              value={settings.setup_seconds ?? 3}
              onChange={(e) => update({ setup_seconds: Number(e.target.value) })}
              style={{ width: 90 }}
            />
          </div>
        </div>
      </details>
      <div className="row">
        <button type="submit" className="btn" disabled={!!running}>
          {page ? "Find moments again" : "Find moments"}
        </button>
        {page ? (
          <span className="subtle">
            Clips you favourited, approved, rejected, trimmed or merged are kept; other candidates are replaced.
          </span>
        ) : null}
      </div>
    </form>
  ) : null;

  return (
    <section className="card stack" aria-labelledby="moments-heading">
      <div className="card-header">
        <h2 id="moments-heading">Moments</h2>
        {page ? <StatusBadge status={page.status} label={mediaStatusLabel(page.status)} /> : null}
      </div>
      {(error ?? loaded.error) ? <Notice tone="error">{error ?? loaded.error}</Notice> : null}
      {page === undefined ? <p className="muted">Loading moments…</p> : null}
      {page === null ? (
        <p className="muted">
          Finds stretches that could stand alone as short clips, from the transcript and the audio. Transcribe the item
          first. Every moment shows the signals behind its score.
        </p>
      ) : null}
      {page && running ? (
        <div className="row" aria-live="polite">
          <span className="subtle">{job?.step ? `Detecting: ${job.step}` : "Waiting to detect"}</span>
          <Progress value={job?.progress ?? 0} label="Detecting moments" />
        </div>
      ) : null}
      {page?.status === "failed" ? <Notice tone="error">{page.error ?? "Detection failed."}</Notice> : null}
      {page?.status === "ready" ? (
        <>
          <p className="subtle">
            {formatInt(page.moment_count)} moments chosen from {formatInt(page.candidate_count)} candidate spans ·{" "}
            {formatDate(page.finished_at)}
            {page.model ? (
              <>
                {" "}
                · content ranked by {page.model} via {page.provider_name}; transcript text went to:{" "}
                <strong>{page.data_destination}</strong>
              </>
            ) : null}
          </p>
          <details>
            <summary>Signals in this run</summary>
            <ul className="signal-states">
              {bySignalOrder(Object.entries(page.signals)).map(([name, s]) => (
                <li key={name}>
                  <span className={`badge ${s.state === "used" ? "badge-ok" : ""}`}>
                    {s.state === "used" ? "Used" : "Not used"}
                  </span>{" "}
                  <strong>{SIGNAL_LABEL[name] ?? name}</strong>
                  {s.state === "used" && s.weight != null ? ` (weight ${s.weight})` : ""}: {s.note}
                </li>
              ))}
            </ul>
          </details>
          {moments.length === 0 ? (
            <p className="muted">
              No moment met the bar. Try shorter or longer limits, add keywords, or turn on AI ranking.
            </p>
          ) : (
            <>
              <div className="row">
                <span className="subtle">
                  {Object.entries(counts)
                    .map(([s, n]) => `${n} ${CLIP_STATUS_LABEL[s].toLowerCase()}`)
                    .join(" · ")}
                </span>
                {selected.size > 0 ? (
                  <span className="row">
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      disabled={selected.size < 2}
                      onClick={() => void mergeSelected()}
                    >
                      Merge {selected.size} clips
                    </button>
                    <button type="button" className="btn btn-sm btn-ghost" onClick={() => setSelected(new Set())}>
                      Clear selection
                    </button>
                  </span>
                ) : null}
                <label className="check" style={{ marginLeft: "auto" }}>
                  <input type="checkbox" checked={hideRejected} onChange={(e) => setHideRejected(e.target.checked)} />
                  Hide rejected
                </label>
              </div>
              <ol className="moments" aria-label="Ranked moments">
                {shown.map((m) => (
                  <MomentCard
                    key={m.id}
                    moment={m}
                    playing={time >= m.start_seconds && time < m.end_seconds}
                    canWrite={canWrite}
                    onSeek={onSeek}
                    onStatus={setStatus}
                    trimming={trimming === m.clip?.id}
                    onTrim={() => setTrimming(trimming === m.clip?.id ? null : (m.clip?.id ?? null))}
                    rendering={rendering === m.clip?.id}
                    onRender={() => setRendering(rendering === m.clip?.id ? null : (m.clip?.id ?? null))}
                    selected={!!m.clip && selected.has(m.clip.id)}
                    onSelect={(on) => m.clip && select(m.clip.id, on)}
                  >
                    {m.clip && trimming === m.clip.id ? (
                      <ClipTrimmer
                        mediaId={mediaId}
                        clip={m.clip}
                        peaks={peaks}
                        duration={duration}
                        time={time}
                        onSeek={onSeek}
                        onPlayRange={onPlayRange}
                        onSave={(s, e) => trim(m.clip!.id, s, e)}
                        onClose={() => setTrimming(null)}
                      />
                    ) : null}
                    {m.clip && rendering === m.clip.id ? (
                      <ClipRenders clip={m.clip} isVideo={isVideo} canWrite={canWrite} onChanged={onRendersChanged} />
                    ) : null}
                  </MomentCard>
                ))}
              </ol>
            </>
          )}
          {page.other_clips.length > 0 ? (
            <div className="stack">
              <h3>Other clips</h3>
              <p className="subtle">Kept from earlier runs, or merged from such clips.</p>
              <ul className="plain-list">
                {page.other_clips.map((c) => (
                  <li key={c.id} className="row">
                    <button type="button" className="btn btn-sm" onClick={() => onSeek(c.start_seconds)}>
                      <Play size={14} strokeWidth={1.75} aria-hidden /> {formatClock(c.start_seconds)}–{formatClock(c.end_seconds)}
                    </button>
                    <span>{c.title ?? "Untitled clip"}</span>
                    <span className="badge">{CLIP_STATUS_LABEL[c.status]}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </>
      ) : null}
      {page?.status !== "queued" && page?.status !== "running" ? form : null}
    </section>
  );
}
