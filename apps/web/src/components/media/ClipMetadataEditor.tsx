"use client";

import { useEffect, useMemo, useState } from "react";

import { Notice, Progress } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ClipOut, MetadataOut } from "@/lib/api/types";
import { formatClock } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";
import { useLoad } from "@/lib/useLoad";

function tagsText(tags: string[]) {
  return tags.map((t) => `#${t}`).join(" ");
}

/** Title, description and hashtags for a clip: an AI draft from the clip's own words, which the
 * user edits and saves. */
export function ClipMetadataEditor({ clip, canWrite }: { clip: ClipOut; canWrite: boolean }) {
  const path = useMemo(() => ({ clip_id: clip.id }), [clip.id]);
  const loaded = useLoad<MetadataOut | null>(async () => {
    const { data, response } = await api.GET("/clips/{clip_id}/metadata", { params: { path } });
    if (data) return data;
    if (response.status === 404) return null;
    throw new Error("Could not load the title and description.");
  }, `metadata-${clip.id}`);
  const meta = loaded.data;
  const reload = loaded.reload;
  const [title, setTitle] = useState<string | null>(null);
  const [description, setDescription] = useState<string | null>(null);
  const [tags, setTags] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const running = meta && (meta.status === "queued" || meta.status === "running");
  const job = useJobStream(running ? meta.job_id : null);
  useEffect(() => {
    if (job && TERMINAL.has(job.status)) void reload();
  }, [job, reload]);

  const shownTitle = title ?? meta?.title ?? "";
  const shownDescription = description ?? meta?.description ?? "";
  const shownTags = tags ?? tagsText(meta?.hashtags ?? []);
  const dirty = title !== null || description !== null || tags !== null;
  const stale =
    meta?.start_seconds != null &&
    (meta.start_seconds !== clip.start_seconds || meta.end_seconds !== clip.end_seconds);

  function forget() {
    setTitle(null);
    setDescription(null);
    setTags(null);
  }

  async function draft() {
    setBusy(true);
    setError(null);
    setSaved(false);
    const { error: err } = await api.POST("/clips/{clip_id}/metadata", { params: { path } });
    if (err) setError(errorMessage(err, "Could not start the draft."));
    forget();
    await reload();
    setBusy(false);
  }

  async function save() {
    setBusy(true);
    setError(null);
    const hashtags = shownTags
      .split(/[\s,]+/)
      .map((t) => t.replace(/^#+/, ""))
      .filter(Boolean);
    const { error: err } = await api.PUT("/clips/{clip_id}/metadata", {
      params: { path },
      body: { title: shownTitle, description: shownDescription, hashtags },
    });
    if (err) setError(errorMessage(err, "Could not save."));
    else {
      forget();
      setSaved(true);
      await reload();
    }
    setBusy(false);
  }

  return (
    <fieldset className="render-form clip-meta" disabled={busy || !!running || !canWrite}>
      <legend>Title, description and hashtags</legend>
      {running ? (
        <Progress value={job?.progress ?? 0} label="Writing a draft from the clip's words" />
      ) : null}
      {meta?.status === "failed" && meta.error ? <Notice tone="error">{meta.error}</Notice> : null}
      {meta && meta.status === "ready" ? (
        <p className="subtle">
          {meta.edited_at
            ? "Edited by you."
            : `AI draft from this clip's transcript only (${meta.model ?? "model"}); numbers and hashtags were checked against the clip's words. Review before posting.`}
          {stale && meta.start_seconds != null && meta.end_seconds != null
            ? ` Written for ${formatClock(meta.start_seconds, true)}–${formatClock(meta.end_seconds, true)}; the clip has been trimmed since.`
            : ""}
        </p>
      ) : null}
      <label className="field-wide">
        Title
        <input type="text" value={shownTitle} maxLength={100} onChange={(e) => setTitle(e.target.value)} />
      </label>
      <label className="field-wide">
        Description
        <textarea rows={3} maxLength={600} value={shownDescription} onChange={(e) => setDescription(e.target.value)} />
      </label>
      <label className="field-wide">
        Hashtags
        <input type="text" value={shownTags} onChange={(e) => setTags(e.target.value)} placeholder="#Topic #AnotherTopic" />
      </label>
      {error ? <Notice tone="error">{error}</Notice> : null}
      {saved && !dirty ? <span className="subtle">Saved.</span> : null}
      {canWrite ? (
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={() => void draft()}>
            {meta?.title ? "Write a new AI draft" : "Write an AI draft"}
          </button>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={!dirty || !shownTitle.trim() || !shownDescription.trim()}
            onClick={() => void save()}
          >
            Save
          </button>
        </div>
      ) : null}
    </fieldset>
  );
}
