"use client";

import { Download, Play } from "lucide-react";
import { useState } from "react";

import { Notice, StatusBadge } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { RenderOut } from "@/lib/api/types";
import { formatClock } from "@/lib/format";
import { useLoad } from "@/lib/useLoad";

const LAYOUT: Record<string, string> = {
  face: "Face-tracked",
  center: "Centre crop",
  blur: "Blurred fill",
  split: "Split",
  audio: "Waveform",
};

/** Every vertical render of this media item in one place, newest first. */
export function MediaRenders({ mediaId, version }: { mediaId: string; version: number }) {
  const renders = useLoad<RenderOut[]>(async () => {
    const { data } = await api.GET("/media/{media_id}/moments", { params: { path: { media_id: mediaId } } });
    if (!data) return [];
    const ids = new Set<string>();
    for (const m of data.moments) if (m.clip) ids.add(m.clip.id);
    for (const c of data.other_clips) ids.add(c.id);
    const lists = await Promise.all(
      [...ids].map(async (id) => (await api.GET("/clips/{clip_id}/renders", { params: { path: { clip_id: id } } })).data?.renders ?? []),
    );
    return lists.flat().sort((a, b) => b.created_at.localeCompare(a.created_at));
  }, `media-renders-${mediaId}-${version}`);
  const list = renders.data ?? [];
  if (!list.length) return null;
  return (
    <section className="card stack renders-card" aria-labelledby="renders-heading">
      <div className="card-header">
        <h2 id="renders-heading">Renders</h2>
        <span className="subtle">{list.length} vertical {list.length === 1 ? "video" : "videos"}, 1080×1920</span>
      </div>
      <ul className="prints">
        {list.map((r) => (
          <Print key={r.id} render={r} />
        ))}
      </ul>
    </section>
  );
}

function Print({ render: r }: { render: RenderOut }) {
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const meta = r.meta as Record<string, number | undefined>;

  async function open() {
    const { data, error: err } = await api.GET("/renders/{render_id}/url", { params: { path: { render_id: r.id } } });
    if (data) setUrl(data.url);
    else setError(errorMessage(err, "Could not open the render."));
  }

  return (
    <li className="print">
      <div className="print-frame">
        {url ? (
          <video src={url} controls autoPlay playsInline preload="metadata" aria-label={`${LAYOUT[r.settings.template ?? "center"]} render`} />
        ) : r.status === "ready" ? (
          <button
            type="button"
            className="print-open"
            onClick={() => void open()}
            aria-label={`Play the ${LAYOUT[r.settings.template ?? "center"]} render`}
          >
            {r.poster_url ? (
              // eslint-disable-next-line @next/next/no-img-element -- short-lived signed URL, already 270x480
              <img src={r.poster_url} alt="" />
            ) : null}
            <span className="print-play">
              <Play size={16} strokeWidth={1.75} fill="currentColor" aria-hidden />
            </span>
          </button>
        ) : (
          <StatusBadge status={r.status} label={r.status === "failed" ? "Failed" : r.status === "rendering" ? "Rendering" : "Queued"} />
        )}
      </div>
      <div className="print-caption">
        <strong>{LAYOUT[r.settings.template ?? "center"]}</strong>
        <span className="subtle">
          {formatClock(r.start_seconds)}–{formatClock(r.end_seconds)}
          {typeof meta.loudness_lufs === "number" ? ` · ${meta.loudness_lufs.toFixed(1)} LUFS` : ""}
        </span>
        {url ? (
          <a className="btn btn-sm btn-ghost" href={url} download>
            <Download size={14} strokeWidth={1.75} aria-hidden /> MP4
          </a>
        ) : null}
      </div>
      {error ? <Notice tone="error">{error}</Notice> : null}
    </li>
  );
}
