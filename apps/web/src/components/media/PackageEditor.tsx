"use client";

import { Plus, X } from "lucide-react";
import { useState } from "react";

import { Notice } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ContentPackage } from "@/lib/api/types";
import { formatClock } from "@/lib/format";

export type PackageDraft = {
  name: string;
  title: string;
  description: string;
  tags: string[];
  chapters: { start: number; title: string }[];
  from_option?: number | null;
  thumbnail_id?: string | null;
};

/** Characters YouTube counts for tags: a space between tags, quotes around tags with spaces. */
export function tagsLength(tags: string[]): number {
  if (!tags.length) return 0;
  return tags.reduce((n, t) => n + t.length + (t.includes(" ") ? 2 : 0), 0) + tags.length - 1;
}

function parseClock(text: string): number | null {
  const parts = text.trim().split(":").map(Number);
  if (!parts.length || parts.some((p) => !Number.isFinite(p) || p < 0)) return null;
  return parts.reduce((total, p) => total * 60 + p, 0);
}

function Counter({ n, max }: { n: number; max: number }) {
  return (
    <span className={`counter${n > max ? " over" : ""}`}>
      {n} / {max}
    </span>
  );
}

/** Edit one package against YouTube's documented limits (shown live; enforced on save). */
export function PackageEditor({
  mediaId,
  initial,
  existing,
  limits,
  thumbnails,
  onSaved,
  onCancel,
}: {
  mediaId: string;
  initial: PackageDraft;
  existing: ContentPackage | null;
  limits: Record<string, number>;
  thumbnails: { id: string; name: string }[];
  onSaved: () => void;
  onCancel: () => void;
}) {
  const [d, setD] = useState<PackageDraft>(initial);
  const [tagText, setTagText] = useState(initial.tags.join(", "));
  const [clocks, setClocks] = useState(initial.chapters.map((c) => formatClock(c.start)));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const tags = tagText.split(",").map((t) => t.trim()).filter(Boolean);
  const set = (patch: Partial<PackageDraft>) => setD((x) => ({ ...x, ...patch }));

  async function save() {
    setBusy(true);
    setError(null);
    const chapters = d.chapters
      .map((c, i) => ({ start: parseClock(clocks[i] ?? "") ?? -1, title: c.title }))
      .filter((c) => c.title.trim() || c.start >= 0);
    if (chapters.some((c) => c.start < 0)) {
      setBusy(false);
      setError("Write chapter times as m:ss, for example 1:05.");
      return;
    }
    const body = { ...d, tags, chapters };
    const res = existing
      ? await api.PUT("/packages/{package_id}", { params: { path: { package_id: existing.id } }, body })
      : await api.POST("/media/{media_id}/packages", { params: { path: { media_id: mediaId } }, body });
    setBusy(false);
    if (res.error) setError(errorMessage(res.error, "Could not save."));
    else onSaved();
  }

  return (
    <fieldset className="package-editor stack" disabled={busy}>
      <legend>{existing ? `Edit “${existing.name}”` : "New package"}</legend>
      <label className="field">
        <span className="label">Name</span>
        <input type="text" value={d.name} maxLength={80} onChange={(e) => set({ name: e.target.value })} />
      </label>
      <label className="field">
        <span className="label row">
          Title <Counter n={d.title.length} max={limits.title} />
        </span>
        <input type="text" value={d.title} onChange={(e) => set({ title: e.target.value })} />
      </label>
      <label className="field">
        <span className="label row">
          Description <Counter n={d.description.length} max={limits.description} />
        </span>
        <textarea rows={6} value={d.description} onChange={(e) => set({ description: e.target.value })} />
      </label>
      <label className="field">
        <span className="label row">
          Tags, comma-separated <Counter n={tagsLength(tags)} max={limits.tags_total} />
        </span>
        <input type="text" value={tagText} onChange={(e) => setTagText(e.target.value)} />
        <span className="hint">Counted as YouTube does: a space between tags, quotes around tags with spaces.</span>
      </label>
      <label className="field">
        <span className="label">Thumbnail</span>
        <select value={d.thumbnail_id ?? ""} onChange={(e) => set({ thumbnail_id: e.target.value || null })}>
          <option value="">None</option>
          {thumbnails.map((t) => (
            <option key={t.id} value={t.id}>
              {t.name}
            </option>
          ))}
        </select>
        {thumbnails.length ? null : <span className="hint">Make thumbnails in the Thumbnails section below.</span>}
      </label>
      <div className="field">
        <span className="label">Chapters</span>
        <span className="hint">
          YouTube shows chapters when the first starts at 0:00, there are at least {limits.chapters_min}, and each is at least{" "}
          {limits.chapter_min_seconds} seconds.
        </span>
        <ol className="chapter-rows">
          {d.chapters.map((c, i) => (
            <li key={i} className="row">
              <input
                type="text"
                aria-label={`Chapter ${i + 1} start`}
                className="chapter-time"
                value={clocks[i] ?? ""}
                onChange={(e) => setClocks((xs) => xs.map((x, j) => (j === i ? e.target.value : x)))}
              />
              <input
                type="text"
                aria-label={`Chapter ${i + 1} title`}
                value={c.title}
                maxLength={100}
                onChange={(e) => set({ chapters: d.chapters.map((x, j) => (j === i ? { ...x, title: e.target.value } : x)) })}
              />
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                aria-label={`Remove chapter ${i + 1}`}
                onClick={() => {
                  set({ chapters: d.chapters.filter((_, j) => j !== i) });
                  setClocks((xs) => xs.filter((_, j) => j !== i));
                }}
              >
                <X size={14} strokeWidth={1.75} aria-hidden />
              </button>
            </li>
          ))}
        </ol>
        <button
          type="button"
          className="btn btn-sm btn-ghost"
          style={{ alignSelf: "flex-start" }}
          onClick={() => {
            set({ chapters: [...d.chapters, { start: 0, title: "" }] });
            setClocks((xs) => [...xs, xs.length ? "" : "0:00"]);
          }}
        >
          <Plus size={14} strokeWidth={1.75} aria-hidden /> Add chapter
        </button>
      </div>
      {error ? <Notice tone="error">{error}</Notice> : null}
      <div className="row">
        <button type="button" className="btn btn-primary" onClick={() => void save()}>
          Save package
        </button>
        <button type="button" className="btn" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </fieldset>
  );
}
