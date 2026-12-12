"use client";

import { Check, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { ThumbnailEditor } from "@/components/media/ThumbnailEditor";
import { ConfirmDialog, Notice, Progress } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { FrameSetOut, ThumbnailFrameOut, ThumbnailOut } from "@/lib/api/types";
import { formatClock } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";
import { useLoad } from "@/lib/useLoad";

// Where YouTube shows thumbnails, at their real CSS sizes.
const SIZES = [
  { label: "Home grid (desktop)", width: 360 },
  { label: "Phone feed", width: 300 },
  { label: "Suggested videos", width: 168 },
];

function Previews({ url, title }: { url: string; title: string }) {
  return (
    <div className="thumb-previews">
      {(["dark", "light"] as const).map((bg) => (
        <div key={bg} className={`thumb-stage stage-${bg}`}>
          {SIZES.map((s) => (
            <figure key={s.width} style={{ width: s.width }}>
              {/* eslint-disable-next-line @next/next/no-img-element -- short-lived signed URL */}
              <img src={url} alt="" width={s.width} height={Math.round((s.width * 9) / 16)} />
              <figcaption style={{ fontSize: s.width < 200 ? 11 : 13 }}>{title}</figcaption>
            </figure>
          ))}
        </div>
      ))}
      <p className="subtle">Shown at {SIZES.map((s) => `${s.width} px (${s.label.toLowerCase()})`).join(", ")}, on dark and light pages.</p>
    </div>
  );
}

function FrameTile({ f, onPick, canWrite }: { f: ThumbnailFrameOut; onPick: () => void; canWrite: boolean }) {
  const m = f.measures as { sharp_rank?: number; face_share?: number; brightness?: number };
  return (
    <li className="frame-tile">
      <button type="button" disabled={!canWrite} onClick={onPick} aria-label={`Use the frame at ${formatClock(f.t)}`}>
        {/* eslint-disable-next-line @next/next/no-img-element -- short-lived signed URL */}
        <img src={f.url} alt="" />
      </button>
      <span className="subtle mono">
        {formatClock(f.t)} · {Math.round(f.score * 100)}
      </span>
      <span className="subtle">
        sharper than {Math.round((m.sharp_rank ?? 0) * 100)}% · {m.face_share ? `face ${Math.round(m.face_share * 100)}% wide` : "no face"}
      </span>
    </li>
  );
}

/** Candidate frames scored in code, a text layer, a server-rendered PNG with its checks, and
 * previews at the sizes viewers see. */
export function ThumbnailsPanel({ mediaId, canWrite, title }: { mediaId: string; canWrite: boolean; title: string }) {
  const path = useMemo(() => ({ media_id: mediaId }), [mediaId]);
  const set = useLoad<FrameSetOut>(async () => {
    const { data, error } = await api.GET("/media/{media_id}/thumbnail-frames", { params: { path } });
    if (!data) throw new Error(errorMessage(error, "Could not load frames."));
    return data;
  }, `frames-${mediaId}`);
  const list = useLoad(async () => {
    const { data, error } = await api.GET("/media/{media_id}/thumbnails", { params: { path } });
    if (!data) throw new Error(errorMessage(error, "Could not load thumbnails."));
    return data.thumbnails;
  }, `thumbs-${mediaId}`);
  const brand = useLoad(async () => {
    const { data } = await api.GET("/profiles");
    const field = data?.profiles.find((p) => p.id === "brand")?.fields.find((f) => f.key === "colours");
    return (field?.attribute?.value as string[] | undefined) ?? [];
  }, "brand-colours");
  const s = set.data;
  const running = s && (s.status === "queued" || s.status === "running");
  const job = useJobStream(running ? s.job_id : null);
  const reloadSet = set.reload;
  useEffect(() => {
    if (job && TERMINAL.has(job.status)) void reloadSet();
  }, [job, reloadSet]);
  const [editing, setEditing] = useState<{ frameId: string | null; frameUrl: string; existing: ThumbnailOut | null } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [toDelete, setToDelete] = useState<ThumbnailOut | null>(null);
  const thumbs = list.data ?? [];

  async function pick() {
    setError(null);
    const { error: err } = await api.POST("/media/{media_id}/thumbnail-frames", { params: { path } });
    if (err) setError(errorMessage(err, "Could not start."));
    await reloadSet();
  }

  return (
    <section className="card stack" aria-labelledby="thumbs-heading">
      <div className="card-header">
        <h2 id="thumbs-heading">Thumbnails</h2>
        {canWrite ? (
          <button type="button" className="btn btn-sm" disabled={!!running} onClick={() => void pick()}>
            {s?.status === "ready" ? "Pick frames again" : "Pick frames"}
          </button>
        ) : null}
      </div>
      <p className="subtle">
        Frames are scored in code: sharpness {Math.round((s?.weights.sharpness ?? 0.45) * 100)}%, face size and confidence{" "}
        {Math.round((s?.weights.face ?? 0.35) * 100)}%, exposure {Math.round((s?.weights.exposure ?? 0.2) * 100)}%.
      </p>
      {error ? <Notice tone="error">{error}</Notice> : null}
      {running ? <Progress value={job?.progress ?? 0} label={job?.step ?? "Picking frames"} /> : null}
      {s?.status === "failed" ? <Notice tone="error">{s.error ?? "Picking frames failed."}</Notice> : null}
      {s?.status === "ready" ? (
        <>
          <p className="subtle">
            Best {s.frames.length} of {s.samples} sampled frames. Choose one to design a thumbnail.
          </p>
          <ul className="frame-grid">
            {s.frames.map((f) => (
              <FrameTile key={f.id} f={f} canWrite={canWrite} onPick={() => setEditing({ frameId: f.id, frameUrl: f.url, existing: null })} />
            ))}
          </ul>
        </>
      ) : null}
      {editing ? (
        <ThumbnailEditor
          key={editing.existing?.id ?? editing.frameId ?? "new"}
          mediaId={mediaId}
          frameId={editing.frameId}
          frameUrl={editing.frameUrl}
          existing={editing.existing}
          brandColours={brand.data ?? []}
          onCancel={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            void list.reload();
          }}
        />
      ) : null}
      {thumbs.map((t) => (
        <article key={t.id} className="thumb-result">
          <div className="row">
            <h3>{t.name}</h3>
            {canWrite ? (
              <span className="row" style={{ marginLeft: "auto" }}>
                <button type="button" className="btn btn-sm" onClick={() => setEditing({ frameId: null, frameUrl: t.frame_url, existing: t })}>
                  Edit
                </button>
                {t.url ? (
                  <a className="btn btn-sm btn-ghost" href={t.url} download={`${t.name}.png`}>
                    PNG
                  </a>
                ) : null}
                <button type="button" className="btn btn-sm btn-ghost btn-danger" onClick={() => setToDelete(t)}>
                  Delete
                </button>
              </span>
            ) : null}
          </div>
          <ul className="thumb-checks">
            {t.checks.map((c) => (
              <li key={c.id} className={c.ok ? "ok" : "bad"}>
                {c.ok ? <Check size={14} strokeWidth={2} aria-label="Passes" /> : <X size={14} strokeWidth={2} aria-label="Needs attention" />} {c.detail}
              </li>
            ))}
          </ul>
          {t.url ? <Previews url={t.url} title={title} /> : null}
        </article>
      ))}
      {!thumbs.length && s?.status !== "ready" && !running ? (
        <p className="muted">No thumbnails yet. Pick frames from the video to start.</p>
      ) : null}
      <ConfirmDialog
        open={toDelete !== null}
        title="Delete this thumbnail?"
        confirmLabel="Delete thumbnail"
        danger
        onConfirm={() => {
          const t = toDelete;
          setToDelete(null);
          if (t)
            void api.DELETE("/thumbnails/{thumbnail_id}", { params: { path: { thumbnail_id: t.id } } }).then(() => list.reload());
        }}
        onClose={() => setToDelete(null)}
      >
        “{toDelete?.name}” will be removed, and detached from any package that uses it.
      </ConfirmDialog>
    </section>
  );
}
