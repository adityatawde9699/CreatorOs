"use client";

import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { MediaStatsPanel } from "@/components/media/MediaStatsPanel";
import { MediaRenders } from "@/components/media/MediaRenders";
import { MomentsPanel } from "@/components/media/MomentsPanel";
import { PackagesPanel } from "@/components/media/PackagesPanel";
import { ThumbnailsPanel } from "@/components/media/ThumbnailsPanel";
import { Thumbnails } from "@/components/media/Thumbnails";
import { TranscriptPanel } from "@/components/media/TranscriptPanel";
import { Waveform } from "@/components/media/Waveform";
import { ConfirmDialog, Notice, PageHeader, Progress, StatusBadge } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { MediaDetail } from "@/lib/api/types";
import { formatBytes, formatClock, formatDate } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";
import {
  containerName,
  DERIVED_ORDER,
  describeMedia,
  mediaStatusLabel,
  type SpriteMeta,
  type Waveform as Peaks,
} from "@/lib/media";
import { must, useLoad } from "@/lib/useLoad";

const DERIVED_LABEL: Record<string, string> = {
  proxy: "Playback copy",
  audio: "Speech audio (16 kHz mono WAV)",
  waveform: "Waveform peaks",
  sprite: "Thumbnail grid",
  poster: "Poster frame",
};

async function derivedUrl(id: string, kind: "proxy" | "waveform" | "sprite") {
  const { data } = await api.GET("/media/{media_id}/derivatives/{kind}", {
    params: { path: { media_id: id, kind } },
  });
  return data?.url ?? null;
}

function describeDerived(meta: Record<string, unknown>): string {
  const parts: string[] = [];
  if (meta.width && meta.height) parts.push(`${String(meta.width)}×${String(meta.height)}`);
  if (meta.video_codec) parts.push(String(meta.video_codec).toUpperCase());
  if (meta.audio_codec) parts.push(String(meta.audio_codec).toUpperCase());
  if (meta.sample_rate) parts.push(`${Number(meta.sample_rate) / 1000} kHz, ${String(meta.channels)} ch`);
  if (meta.duration_seconds) parts.push(formatClock(Number(meta.duration_seconds), true));
  if (meta.count) parts.push(`${String(meta.count)} frames, every ${String(meta.interval)} s`);
  if (meta.length) parts.push(`${String(meta.length)} points, ${String(meta.peaks_per_second)} per second`);
  return parts.join(" · ");
}

interface Controls {
  seek: (seconds: number) => void;
  playRange: (start: number, end: number) => void;
}

function Player({
  media,
  time,
  onTime,
  controlsRef,
  onPeaks,
}: {
  media: MediaDetail;
  time: number;
  onTime: (seconds: number) => void;
  controlsRef: React.MutableRefObject<Controls>;
  onPeaks: (peaks: Peaks | null) => void;
}) {
  const el = useRef<HTMLVideoElement & HTMLAudioElement>(null);
  const [urls, setUrls] = useState<{ proxy: string | null; sprite: string | null; peaks: Peaks | null } | null>(null);
  const setTime = onTime;
  const sprite = media.derivatives.find((d) => d.kind === "sprite");
  const duration = media.duration_seconds ?? 0;

  useEffect(() => {
    let live = true;
    void (async () => {
      const [proxy, spriteUrl, waveUrl] = await Promise.all([
        derivedUrl(media.id, "proxy"),
        sprite ? derivedUrl(media.id, "sprite") : Promise.resolve(null),
        media.derivatives.some((d) => d.kind === "waveform") ? derivedUrl(media.id, "waveform") : Promise.resolve(null),
      ]);
      const peaks = waveUrl ? ((await (await fetch(waveUrl)).json()) as Peaks) : null;
      if (live) {
        setUrls({ proxy, sprite: spriteUrl, peaks });
        onPeaks(peaks);
      }
    })();
    return () => {
      live = false;
    };
  }, [media.id, media.derivatives, sprite, onPeaks]);
  const stopAt = useRef<number | null>(null);

  function seek(seconds: number) {
    if (el.current) el.current.currentTime = seconds;
    setTime(seconds);
  }
  useEffect(() => {
    controlsRef.current = {
      seek: (seconds: number) => {
        stopAt.current = null;
        if (el.current) el.current.currentTime = seconds;
        onTime(seconds);
      },
      playRange: (start: number, end: number) => {
        if (!el.current) return;
        el.current.currentTime = start;
        stopAt.current = end;
        onTime(start);
        void el.current.play();
      },
    };
  }, [controlsRef, onTime]);

  if (!urls) return <p className="muted">Loading the player…</p>;
  if (!urls.proxy) return <Notice tone="error">The playback copy is missing. Reprocess this item.</Notice>;
  const common = {
    ref: el,
    src: urls.proxy,
    controls: true,
    preload: "metadata" as const,
    onTimeUpdate: () => {
      const now = el.current?.currentTime ?? 0;
      if (stopAt.current !== null && now >= stopAt.current) {
        stopAt.current = null;
        el.current?.pause();
      }
      setTime(now);
    },
    onSeeked: () => setTime(el.current?.currentTime ?? 0),
  };
  return (
    <section className="card stack" aria-label="Player">
      {media.kind === "video" ? (
        <video {...common} className="player" poster={media.poster_url ?? undefined} />
      ) : (
        <audio {...common} className="player-audio" />
      )}
      {urls.peaks ? <Waveform peaks={urls.peaks} duration={duration} time={time} onSeek={seek} /> : null}
      {urls.sprite && sprite ? (
        <Thumbnails url={urls.sprite} meta={sprite.meta as unknown as SpriteMeta} duration={duration} onSeek={seek} />
      ) : null}
      <span className="subtle">
        {formatClock(time, true)} / {formatClock(duration, true)} · click the waveform or a thumbnail to jump; arrow
        keys move 5 s (Shift: 30 s).
      </span>
    </section>
  );
}

export function MediaDetailView() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { canWrite } = useAuth();
  const media = useLoad(
    async () => must(await api.GET("/media/{media_id}", { params: { path: { media_id: id } } }), "media item"),
    `media-${id}`,
  );
  const m = media.data;
  const working = m && (m.status === "queued" || m.status === "processing");
  const job = useJobStream(working ? m.ingest_job_id : null);
  const reload = media.reload;
  useEffect(() => {
    if (job && TERMINAL.has(job.status)) void reload();
  }, [job, reload]);

  const [title, setTitle] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [time, setTime] = useState(0);
  const controlsRef = useRef<Controls>({ seek: () => undefined, playRange: () => undefined });
  const [peaks, setPeaks] = useState<Peaks | null>(null);
  const [renderVersion, setRenderVersion] = useState(0);
  const rendersChanged = useCallback(() => setRenderVersion((v) => v + 1), []);

  async function rename(event: React.FormEvent) {
    event.preventDefault();
    if (!title?.trim()) return;
    setBusy(true);
    const { data, error: err } = await api.PATCH("/media/{media_id}", {
      params: { path: { media_id: id } },
      body: { title: title.trim() },
    });
    setBusy(false);
    if (!data) setError(errorMessage(err, "Could not rename."));
    else setTitle(null);
    await reload();
  }

  async function reprocess() {
    setBusy(true);
    setError(null);
    const { data, error: err } = await api.POST("/media/{media_id}/reprocess", { params: { path: { media_id: id } } });
    setBusy(false);
    if (!data) setError(errorMessage(err, "Could not reprocess."));
    await reload();
  }

  async function remove() {
    setBusy(true);
    const { error: err, response } = await api.DELETE("/media/{media_id}", { params: { path: { media_id: id } } });
    setBusy(false);
    if (!response.ok) {
      setConfirmDelete(false);
      setError(errorMessage(err, "Could not remove."));
      return;
    }
    router.push("/media");
  }

  if (media.error) return <Notice tone="error">{media.error}</Notice>;
  if (!m) return <p className="muted">Loading media…</p>;

  const facts: [string, string][] = [
    ["Length", formatClock(m.duration_seconds, true)],
    ["Picture", m.kind === "video" ? describeMedia(m) : "None (audio only)"],
    ["Video codec", m.video_codec ?? "—"],
    ["Audio", m.audio_codec ? `${m.audio_codec}, ${(m.sample_rate ?? 0) / 1000} kHz, ${m.channels} ch` : "None"],
    ["Container", containerName(m.container)],
    ["Original size", formatBytes(m.size_bytes)],
    ["Added", formatDate(m.created_at)],
    ["Ready", formatDate(m.ready_at)],
  ];

  return (
    <div className="stack">
      <PageHeader
        title={m.title}
        description="Read with ffprobe; derived files are made with FFmpeg and checked before they're kept."
      />
      <div className="row">
        <StatusBadge status={m.status} label={mediaStatusLabel(m.status)} />
        {canWrite && !working ? (
          <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void reprocess()}>
            Reprocess
          </button>
        ) : null}
        {canWrite && !working ? (
          <button type="button" className="btn btn-sm btn-ghost btn-danger" onClick={() => setConfirmDelete(true)}>
            Remove
          </button>
        ) : null}
      </div>
      {error ? <Notice tone="error">{error}</Notice> : null}
      {m.error ? <Notice tone="error">{m.error}</Notice> : null}
      {m.warnings.map((w) => (
        <Notice key={w} tone="info">
          {w}
        </Notice>
      ))}
      {working ? (
        <section className="card row" aria-live="polite">
          <span className="subtle">{job?.step ? `Processing: ${job.step}` : "Waiting to process"}</span>
          <Progress value={job?.progress ?? 0} label="Processing" />
        </section>
      ) : null}
      {m.status === "ready" ? (
        <div className="media-studio">
          <div className="media-main">
            <Player media={m} time={time} onTime={setTime} controlsRef={controlsRef} onPeaks={setPeaks} />
            <MediaRenders mediaId={m.id} version={renderVersion} />
            <PackagesPanel mediaId={m.id} canWrite={canWrite} />
            {m.kind === "video" ? <ThumbnailsPanel mediaId={m.id} canWrite={canWrite} title={m.title} /> : null}
            <TranscriptPanel mediaId={m.id} time={time} canWrite={canWrite} onSeek={(s) => controlsRef.current.seek(s)} />
          </div>
          <MomentsPanel
            mediaId={m.id}
            time={time}
            canWrite={canWrite}
            onSeek={(s) => controlsRef.current.seek(s)}
            onPlayRange={(a, b) => controlsRef.current.playRange(a, b)}
            peaks={peaks}
            duration={m.duration_seconds ?? 0}
            isVideo={m.kind === "video"}
            onRendersChanged={rendersChanged}
          />
        </div>
      ) : null}
      {m.status === "ready" ? <MediaStatsPanel mediaId={m.id} /> : null}

      <section className="card stack" aria-labelledby="facts-heading">
        <div className="card-header">
          <h2 id="facts-heading">Details</h2>
        </div>
        <dl className="facts">
          {facts.map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
        {canWrite ? (
          <form className="row" method="post" style={{ alignItems: "flex-end" }} onSubmit={rename}>
            <div className="field" style={{ flex: 1, maxWidth: 420 }}>
              <label htmlFor="media-title">Title</label>
              <input
                id="media-title"
                type="text"
                maxLength={500}
                value={title ?? m.title}
                onChange={(e) => setTitle(e.target.value)}
              />
            </div>
            <button
              type="submit"
              className="btn"
              disabled={busy || title === null || !title.trim() || title === m.title}
            >
              Rename
            </button>
          </form>
        ) : null}
      </section>

      {m.derivatives.length > 0 ? (
        <section className="card stack" aria-labelledby="derived-heading">
          <div className="card-header">
            <h2 id="derived-heading">Derived files</h2>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">File</th>
                  <th scope="col">Checked with ffprobe</th>
                  <th scope="col" className="num">
                    Size
                  </th>
                </tr>
              </thead>
              <tbody>
                {[...m.derivatives]
                  .sort((a, b) => DERIVED_ORDER.indexOf(a.kind) - DERIVED_ORDER.indexOf(b.kind))
                  .map((d) => (
                    <tr key={d.kind}>
                      <td>{DERIVED_LABEL[d.kind] ?? d.kind}</td>
                      <td>{describeDerived(d.meta)}</td>
                      <td className="num">{formatBytes(d.size_bytes)}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      <ConfirmDialog
        open={confirmDelete}
        title="Remove this media item?"
        confirmLabel="Remove media"
        danger
        busy={busy}
        onConfirm={() => void remove()}
        onClose={() => setConfirmDelete(false)}
      >
        <strong>{m.title}</strong> and its derived files will be removed. The original file stays in Files.
      </ConfirmDialog>
    </div>
  );
}
