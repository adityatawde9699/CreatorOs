"use client";

import { useEffect, useMemo, useState } from "react";

import { ClipMetadataEditor } from "@/components/media/ClipMetadataEditor";
import { Notice, Progress, StatusBadge } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ClipOut, RenderList, RenderOut, RenderSettings } from "@/lib/api/types";
import { formatBytes, formatClock, formatDate } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";
import { useLoad } from "@/lib/useLoad";

type Template = NonNullable<RenderSettings["template"]>;
type Corner = "bottom-right" | "bottom-left" | "top-right" | "top-left";

// Split layout: the whole frame on top, and a corner of the frame (usually the facecam) below.
const CORNER_SIZE = 0.3;
function cornerRect(corner: Corner) {
  const right = corner.endsWith("right");
  const bottom = corner.startsWith("bottom");
  return { x: right ? 1 - CORNER_SIZE : 0, y: bottom ? 1 - CORNER_SIZE : 0, w: CORNER_SIZE, h: CORNER_SIZE };
}

const STATUS_LABEL: Record<string, string> = {
  queued: "Queued",
  rendering: "Rendering",
  ready: "Ready",
  failed: "Failed",
};

/** Render a clip as a vertical 1080×1920 MP4: pick a layout, caption it, then play or download. */
export function ClipRenders({
  clip,
  isVideo,
  canWrite,
  onChanged,
}: {
  clip: ClipOut;
  isVideo: boolean;
  canWrite: boolean;
  onChanged?: () => void;
}) {
  const path = useMemo(() => ({ clip_id: clip.id }), [clip.id]);
  const loaded = useLoad<RenderList>(async () => {
    const { data } = await api.GET("/clips/{clip_id}/renders", { params: { path } });
    if (!data) throw new Error("Could not load the renders.");
    return data;
  }, `renders-${clip.id}`);
  const list = loaded.data;
  const reload = loaded.reload;
  const [template, setTemplate] = useState<Template>(isVideo ? "center" : "audio");
  const [focus, setFocus] = useState(50);
  const [corner, setCorner] = useState<Corner>("bottom-right");
  const [topShare, setTopShare] = useState(60);
  const [captions, setCaptions] = useState(true);
  const [position, setPosition] = useState<"lower" | "center">("lower");
  const [background, setBackground] = useState("#101418");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const active = list?.renders.find((r) => r.status === "queued" || r.status === "rendering");
  const job = useJobStream(active?.job_id ?? null);
  useEffect(() => {
    if (job && TERMINAL.has(job.status)) void reload().then(() => onChanged?.());
  }, [job, reload, onChanged]);

  const templates = (list?.templates ?? []).filter((t) => (isVideo ? true : t.id === "audio"));
  const spanChanged = (r: RenderOut) => r.start_seconds !== clip.start_seconds || r.end_seconds !== clip.end_seconds;

  async function start() {
    setBusy(true);
    setError(null);
    const body: RenderSettings = { template, captions, caption_position: position };
    if (template === "center") body.focus_x = focus / 100;
    if (template === "split") {
      body.top = { x: 0, y: 0, w: 1, h: 1 };
      body.bottom = cornerRect(corner);
      body.top_share = topShare / 100;
    }
    if (template === "audio") body.background = background;
    const { error: err } = await api.POST("/clips/{clip_id}/renders", { params: { path }, body });
    if (err) setError(errorMessage(err, "Could not start the render."));
    await reload();
    onChanged?.();
    setBusy(false);
  }

  async function remove(id: string) {
    setError(null);
    const { error: err } = await api.DELETE("/renders/{render_id}", { params: { path: { render_id: id } } });
    if (err) setError(errorMessage(err, "Could not remove the render."));
    await reload();
    onChanged?.();
  }

  return (
    <div className="renders stack" aria-label="Vertical renders">
      <ClipMetadataEditor clip={clip} canWrite={canWrite} />
      {canWrite ? (
        <fieldset className="render-form" disabled={busy}>
          <legend>Render 1080×1920 for Shorts, Reels and TikTok</legend>
          <label>
            Layout{" "}
            <select value={template} onChange={(e) => setTemplate(e.target.value as Template)}>
              {templates.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
          </label>
          {template === "center" ? (
            <label>
              Crop position{" "}
              <input
                type="range"
                min={0}
                max={100}
                value={focus}
                onChange={(e) => setFocus(Number(e.target.value))}
                aria-valuetext={focus < 34 ? "left" : focus > 66 ? "right" : "centre"}
              />{" "}
              <span className="subtle">{focus < 34 ? "Left" : focus > 66 ? "Right" : "Centre"}</span>
            </label>
          ) : null}
          {template === "split" ? (
            <>
              <label>
                Bottom area (e.g. facecam){" "}
                <select value={corner} onChange={(e) => setCorner(e.target.value as Corner)}>
                  <option value="bottom-right">Bottom-right corner</option>
                  <option value="bottom-left">Bottom-left corner</option>
                  <option value="top-right">Top-right corner</option>
                  <option value="top-left">Top-left corner</option>
                </select>
              </label>
              <label>
                Height of the top area{" "}
                <input
                  type="range"
                  min={30}
                  max={70}
                  value={topShare}
                  onChange={(e) => setTopShare(Number(e.target.value))}
                />{" "}
                <span className="subtle">{topShare}%</span>
              </label>
            </>
          ) : null}
          {template === "audio" ? (
            <label>
              Background <input type="color" value={background} onChange={(e) => setBackground(e.target.value)} />
            </label>
          ) : null}
          <label className="check">
            <input type="checkbox" checked={captions} onChange={(e) => setCaptions(e.target.checked)} />
            Burn in captions from the transcript
          </label>
          {captions ? (
            <label>
              Caption position{" "}
              <select value={position} onChange={(e) => setPosition(e.target.value as "lower" | "center")}>
                <option value="lower">Lower third (clear of platform buttons)</option>
                <option value="center">Centre</option>
              </select>
            </label>
          ) : null}
          <p className="subtle">
            Renders {formatClock(clip.start_seconds, true)}–{formatClock(clip.end_seconds, true)} at −14 LUFS. Each
            file is checked with ffprobe and a loudness measurement before it&apos;s kept.
          </p>
          <button type="button" className="btn btn-primary btn-sm" onClick={() => void start()}>
            {busy ? "Starting…" : "Render"}
          </button>
        </fieldset>
      ) : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      {loaded.error ? <Notice tone="error">{loaded.error}</Notice> : null}
      {list && list.renders.length > 0 ? (
        <ul className="plain-list render-list">
          {list.renders.map((r) => (
            <RenderItem
              key={r.id}
              render={r}
              progress={r.id === active?.id ? job : null}
              stale={spanChanged(r)}
              canWrite={canWrite}
              onRemove={() => void remove(r.id)}
            />
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function RenderItem({
  render: r,
  progress,
  stale,
  canWrite,
  onRemove,
}: {
  render: RenderOut;
  progress: { progress: number; step?: string | null } | null;
  stale: boolean;
  canWrite: boolean;
  onRemove: () => void;
}) {
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const meta = r.meta as Record<string, number | string | boolean | null>;
  const tracking = r.meta.face_tracking as
    | { samples: number; samples_with_face: number; fallback_to_centre: boolean; cuts: number }
    | undefined;
  const name = {
    face: "Face-tracked",
    center: "Centre crop",
    blur: "Blurred fill",
    split: "Split",
    audio: "Waveform",
  }[r.settings.template ?? "center"];

  async function open() {
    setError(null);
    const { data, error: err } = await api.GET("/renders/{render_id}/url", { params: { path: { render_id: r.id } } });
    if (data) setUrl(data.url);
    else setError(errorMessage(err, "Could not open the render."));
  }

  return (
    <li className="render-item stack">
      <div className="row">
        <StatusBadge status={r.status} label={STATUS_LABEL[r.status]} />
        <span>
          {name}
          {r.settings.captions ? " · captions" : ""} · {formatClock(r.start_seconds, true)}–
          {formatClock(r.end_seconds, true)}
        </span>
        <span className="subtle">{formatDate(r.created_at)}</span>
        {stale ? <span className="subtle">(clip trimmed since)</span> : null}
        {r.status === "ready" ? (
          <button type="button" className="btn btn-sm" onClick={() => void open()}>
            {url ? "Reload link" : "Preview"}
          </button>
        ) : null}
        {canWrite && (r.status === "ready" || r.status === "failed") ? (
          <button type="button" className="btn btn-sm" onClick={onRemove}>
            Remove
          </button>
        ) : null}
      </div>
      {r.status === "queued" || r.status === "rendering" ? (
        <Progress value={progress?.progress ?? 0} label={progress?.step ? `Render: ${progress.step}` : "Render"} />
      ) : null}
      {r.status === "failed" && r.error ? <Notice tone="error">{r.error}</Notice> : null}
      {r.status === "ready" ? (
        <p className="subtle">
          Checked: {String(meta.width)}×{String(meta.height)} H.264, {String(meta.sample_rate)} Hz stereo AAC,{" "}
          {Number(meta.duration_seconds).toFixed(1)} s, {Number(meta.loudness_lufs).toFixed(1)} LUFS, peak{" "}
          {Number(meta.true_peak_dbtp).toFixed(1)} dBTP, {formatBytes(r.size_bytes ?? 0)}
          {meta.caption_words ? `, ${String(meta.caption_words)} captioned words` : ""}
          {tracking
            ? tracking.fallback_to_centre
              ? `. No face found in enough frames (${tracking.samples_with_face} of ${tracking.samples}), so it was centre-cropped`
              : `. Face found in ${tracking.samples_with_face} of ${tracking.samples} sampled frames, ${tracking.cuts} cuts`
            : ""}
          .
        </p>
      ) : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      {url ? (
        <div className="render-preview">
          <video src={url} controls playsInline preload="metadata" aria-label="Rendered clip" />
          <a className="btn btn-sm" href={url} download>
            Download MP4
          </a>
        </div>
      ) : null}
    </li>
  );
}
