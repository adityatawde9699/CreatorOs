"use client";

import { Check, Quote } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import { AbTests } from "@/components/media/AbTests";
import { PackageEditor, type PackageDraft } from "@/components/media/PackageEditor";
import { ConfirmDialog, Notice, Progress, TestStrip } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ContentPackage, PackageListOut, PackageSuggestion, TitleOption } from "@/lib/api/types";
import { formatClock, formatDate } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";
import { useLoad } from "@/lib/useLoad";

const DIMENSION: Record<string, string> = {
  relevance: "Relevance",
  clarity: "Clarity",
  specificity: "Specificity",
  curiosity: "Curiosity",
  audience_fit: "Audience fit",
  delivery: "Delivers",
};

function OptionRow({ option, index, canWrite, onUse }: { option: TitleOption; index: number; canWrite: boolean; onUse: () => void }) {
  return (
    <li className="title-option">
      <div className="row title-option-head">
        <strong className="title-option-text">{option.title}</strong>
        <span className="subtle">{option.title.length} characters</span>
      </div>
      <div className="row">
        {option.overall != null ? (
          <span className="row rating" title={Object.entries(option.scores).map(([k, v]) => `${DIMENSION[k] ?? k} ${v}/5`).join(" · ")}>
            <TestStrip value={option.overall / 5} steps={5} state={option.misleading ? "rejected" : "done"} />
            <span>
              {option.overall.toFixed(1)}
              <span className="subtle"> / 5 AI estimate</span>
            </span>
          </span>
        ) : null}
        {option.misleading ? <span className="badge badge-danger">Not delivered</span> : null}
        {canWrite ? (
          <button type="button" className="btn btn-sm" onClick={onUse} style={{ marginLeft: "auto" }}>
            Use title {index + 1}
          </button>
        ) : null}
      </div>
      {option.quote ? (
        <p className="title-quote">
          <Quote size={12} strokeWidth={1.75} aria-hidden /> Delivered by: “{option.quote}”
        </p>
      ) : null}
      {option.problems.length ? <p className="subtle danger-text">{option.problems.join(" ")}</p> : null}
    </li>
  );
}

function PackageCard({
  p,
  canWrite,
  onEdit,
  onChoose,
  onRemove,
  onPublish,
}: {
  p: ContentPackage;
  canWrite: boolean;
  onEdit: () => void;
  onChoose: () => void;
  onRemove: () => void;
  onPublish: () => void;
}) {
  return (
    <li className={`package-card${p.chosen ? " chosen" : ""}`}>
      <div className="row">
        <strong>{p.name}</strong>
        {p.chosen ? (
          <span className="badge badge-ok">Chosen</span>
        ) : null}
      </div>
      {p.thumbnail_url ? (
        // eslint-disable-next-line @next/next/no-img-element -- short-lived signed URL
        <img className="package-thumb" src={p.thumbnail_url} alt="" />
      ) : null}
      <p className="package-title">{p.title}</p>
      <p className="subtle">{p.title.length} / 100 characters</p>
      {p.description ? <p className="package-desc">{p.description}</p> : <p className="subtle">No description</p>}
      {p.tags.length ? (
        <p className="subtle">
          {p.tags.length} tags · {p.tags_length} / 500 characters
        </p>
      ) : null}
      {p.chapters.length ? (
        <ol className="package-chapters">
          {p.chapters.map((c) => (
            <li key={c.start}>
              <span className="mono">{formatClock(c.start)}</span> {c.title}
            </li>
          ))}
        </ol>
      ) : null}
      {p.chapter_problems.length ? <Notice tone="warn">{p.chapter_problems.join(" ")}</Notice> : null}
      <p className="subtle">Updated {formatDate(p.updated_at)}</p>
      {canWrite ? (
        <div className="row">
          {!p.chosen ? (
            <button type="button" className="btn btn-sm" onClick={onChoose}>
              <Check size={14} strokeWidth={1.75} aria-hidden /> Choose
            </button>
          ) : null}
          <button type="button" className="btn btn-sm" onClick={onEdit}>
            Edit
          </button>
          <button type="button" className="btn btn-sm" onClick={onPublish}>
            Start publishing
          </button>
          <button type="button" className="btn btn-sm btn-ghost btn-danger" onClick={onRemove}>
            Delete
          </button>
        </div>
      ) : null}
    </li>
  );
}

/** Title, description, tags and chapters for this video: drafted by AI from the transcript and
 * checked against it, edited by the creator, saved as packages and compared side by side. */
export function PackagesPanel({ mediaId, canWrite }: { mediaId: string; canWrite: boolean }) {
  const router = useRouter();
  const path = useMemo(() => ({ media_id: mediaId }), [mediaId]);
  const suggestion = useLoad<PackageSuggestion | null>(async () => {
    const { data, response } = await api.GET("/media/{media_id}/package-suggestions", { params: { path } });
    if (data) return data;
    if (response.status === 404) return null;
    throw new Error("Could not load the packaging draft.");
  }, `pkg-suggestion-${mediaId}`);
  const list = useLoad<PackageListOut>(async () => {
    const { data, error } = await api.GET("/media/{media_id}/packages", { params: { path } });
    if (!data) throw new Error(errorMessage(error, "Could not load packages."));
    return data;
  }, `packages-${mediaId}`);
  const s = suggestion.data;
  const running = s && (s.status === "queued" || s.status === "running");
  const job = useJobStream(running ? s.job_id : null);
  const reloadSuggestion = suggestion.reload;
  useEffect(() => {
    if (job && TERMINAL.has(job.status)) void reloadSuggestion();
  }, [job, reloadSuggestion]);
  const [editing, setEditing] = useState<{ draft: PackageDraft; existing: ContentPackage | null } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [toDelete, setToDelete] = useState<ContentPackage | null>(null);
  const packages = list.data?.packages ?? [];
  const thumbs = useLoad(async () => {
    const { data } = await api.GET("/media/{media_id}/thumbnails", { params: { path } });
    return (data?.thumbnails ?? []).map((t) => ({ id: t.id, name: t.name }));
  }, `pkg-thumbs-${mediaId}-${editing ? "open" : "closed"}`);

  async function draft() {
    setError(null);
    const { error: err } = await api.POST("/media/{media_id}/package-suggestions", { params: { path } });
    if (err) setError(errorMessage(err, "Could not start the draft."));
    await reloadSuggestion();
  }

  function fromOption(i: number) {
    if (!s) return;
    setEditing({
      existing: null,
      draft: {
        name: `Option ${i + 1}`,
        title: s.titles[i].title,
        description: s.description ?? "",
        tags: s.tags,
        chapters: s.chapters,
        from_option: i,
      },
    });
  }

  async function act(fn: () => Promise<{ error?: unknown }>, fallback: string) {
    setError(null);
    const { error: err } = await fn();
    if (err) setError(errorMessage(err, fallback));
    await list.reload();
  }

  return (
    <section className="card stack" aria-labelledby="packages-heading">
      <div className="card-header">
        <h2 id="packages-heading">Packages</h2>
        {canWrite ? (
          <div className="row">
            <button type="button" className="btn btn-sm" disabled={!!running} onClick={() => void draft()}>
              {s ? "Draft again with AI" : "Draft with AI"}
            </button>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setEditing({ existing: null, draft: { name: "Package", title: "", description: "", tags: [], chapters: [] } })}
            >
              New package
            </button>
          </div>
        ) : null}
      </div>
      <p className="subtle">
        The title, description, tags and chapters this video would be published with. Make a few, compare them, choose one.
      </p>
      {error ? <Notice tone="error">{error}</Notice> : null}
      {running ? <Progress value={job?.progress ?? 0} label={job?.step ?? "Drafting from the transcript"} /> : null}
      {s?.status === "failed" ? <Notice tone="error">{s.error ?? "The draft failed."}</Notice> : null}
      {s?.status === "ready" ? (
        <div className="stack" style={{ gap: 8 }}>
          <h3>AI title options</h3>
          <p className="subtle">
            Drafted {formatDate(s.finished_at)} from the transcript only
            {s.truncated ? ` (its first ${s.segments_used} segments; the rest was too long)` : ""}, by {s.model}. Ratings
            are an AI estimate, not a prediction of clicks; “Delivered by” is the passage the code found in the transcript.
          </p>
          <ol className="title-options">
            {s.titles.map((o, i) => (
              <OptionRow key={o.title} option={o} index={i} canWrite={canWrite} onUse={() => fromOption(i)} />
            ))}
          </ol>
          {s.chapter_problems.length ? <Notice tone="warn">Suggested chapters: {s.chapter_problems.join(" ")}</Notice> : null}
          {s.description_problems.length ? <Notice tone="warn">Suggested description: {s.description_problems.join(" ")}</Notice> : null}
        </div>
      ) : null}
      {editing && list.data ? (
        <PackageEditor
          key={editing.existing?.id ?? `new-${editing.draft.from_option ?? "blank"}`}
          mediaId={mediaId}
          initial={editing.draft}
          existing={editing.existing}
          limits={list.data.limits}
          thumbnails={thumbs.data ?? []}
          onCancel={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            void list.reload();
          }}
        />
      ) : null}
      {packages.length ? (
        <ul className="package-grid">
          {packages.map((p) => (
            <PackageCard
              key={p.id}
              p={p}
              canWrite={canWrite}
              onEdit={() =>
                setEditing({
                  existing: p,
                  draft: {
                    name: p.name,
                    title: p.title,
                    description: p.description,
                    tags: p.tags,
                    chapters: p.chapters,
                    from_option: p.from_option,
                    thumbnail_id: p.thumbnail_id,
                  },
                })
              }
              onChoose={() => void act(() => api.POST("/packages/{package_id}/choose", { params: { path: { package_id: p.id } } }), "Could not choose.")}
              onRemove={() => setToDelete(p)}
              onPublish={() =>
                void (async () => {
                  setError(null);
                  const { error: err, response } = await api.POST("/packages/{package_id}/publication", {
                    params: { path: { package_id: p.id } },
                  });
                  if (err && response.status !== 409) setError(errorMessage(err, "Could not start publishing."));
                  else router.push("/publishing");
                })()
              }
            />
          ))}
        </ul>
      ) : s?.status !== "ready" && !editing ? (
        <p className="muted">No packages yet. Draft options with AI from the transcript, or write one yourself.</p>
      ) : null}
      <AbTests mediaId={mediaId} packages={packages} canWrite={canWrite} />
      <ConfirmDialog
        open={toDelete !== null}
        title="Delete this package?"
        confirmLabel="Delete package"
        danger
        onConfirm={() => {
          const p = toDelete;
          setToDelete(null);
          if (p) void act(() => api.DELETE("/packages/{package_id}", { params: { path: { package_id: p.id } } }), "Could not delete.");
        }}
        onClose={() => setToDelete(null)}
      >
        “{toDelete?.name}” will be removed. The video itself is not affected.
      </ConfirmDialog>
    </section>
  );
}
