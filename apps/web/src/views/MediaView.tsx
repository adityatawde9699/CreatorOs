"use client";

import Link from "next/link";
import { useCallback, useRef, useState } from "react";

import { type AddTask, AddFileRow } from "@/components/AddFileRow";
import { useAuth } from "@/components/AuthContext";
import { ConfirmDialog, Empty, Notice, PageHeader, StatusBadge } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { JobOut, MediaOut, UploadPolicy } from "@/lib/api/types";
import { formatBytes, formatClock, formatDate } from "@/lib/format";
import { describeMedia, mediaStatusLabel } from "@/lib/media";
import { UploadFailed, uploadFile } from "@/lib/upload";
import { must, useLoad } from "@/lib/useLoad";

async function startMedia(fileId: string): Promise<string | null> {
  const { data, error } = await api.POST("/media", { body: { file_id: fileId } });
  if (!data) throw new Error(errorMessage(error, "Could not add the media file."));
  return data.ingest_job_id ?? null;
}

function mediaResult(job: JobOut) {
  if (job.output?.status === "ready") {
    return (
      <span className="row">
        <StatusBadge status="ready" label="Ready" />
        <span className="subtle">{formatClock(Number(job.output.duration_seconds))}</span>
      </span>
    );
  }
  return <StatusBadge status="failed" label={`Failed: ${String(job.output?.error ?? "")}`} />;
}

export function MediaView() {
  const { canWrite } = useAuth();
  const media = useLoad(async () => must(await api.GET("/media"), "media"), "media");
  const policy = useLoad(async () => must(await api.GET("/files/policy"), "upload rules"), "policy");
  const files = useLoad(
    async () =>
      must(
        await api.GET("/files", { params: { query: { purpose: "media", status: "verified", limit: 200 } } }),
        "media files",
      ),
    "media-files",
  );
  const [tasks, setTasks] = useState<AddTask[]>([]);
  const [chosenFile, setChosenFile] = useState("");
  const [toDelete, setToDelete] = useState<MediaOut | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const reloadMedia = media.reload;
  const reloadFiles = files.reload;

  const refresh = useCallback(async () => {
    await Promise.all([reloadMedia(), reloadFiles()]);
  }, [reloadMedia, reloadFiles]);

  const update = useCallback((key: string, patch: Partial<AddTask>) => {
    setTasks((all) => all.map((t) => (t.key === key ? { ...t, ...patch } : t)));
  }, []);

  const rule = policy.data?.purposes.find((p) => p.purpose === "media");
  const used = new Set(media.data?.map((m) => m.file_id));
  const available = files.data?.filter((f) => !used.has(f.id)) ?? [];

  function uploadMedia(list: FileList | null, rules: UploadPolicy | undefined) {
    if (!list || list.length === 0) return;
    if (!rules) {
      setActionError("Upload rules are still loading. Please try again in a moment.");
      return;
    }
    setActionError(null);
    for (const file of Array.from(list)) {
      const controller = new AbortController();
      const task: AddTask = {
        key: crypto.randomUUID(),
        name: file.name,
        size: file.size,
        uploadProgress: 0,
        uploadError: null,
        file: null,
        controller,
      };
      setTasks((all) => [task, ...all]);
      uploadFile(file, rules, (p) => update(task.key, { uploadProgress: p }), controller.signal)
        .then((record) => update(task.key, { file: record, uploadProgress: 1 }))
        .catch((err: unknown) =>
          update(task.key, { uploadError: err instanceof UploadFailed ? err.message : "Upload failed." }),
        );
    }
  }

  function addExisting() {
    const file = available.find((f) => f.id === chosenFile);
    if (!file) return;
    setChosenFile("");
    setTasks((all) => [
      {
        key: crypto.randomUUID(),
        name: file.filename,
        size: file.size_bytes,
        uploadProgress: 1,
        uploadError: null,
        file,
        controller: null,
      },
      ...all,
    ]);
  }

  async function confirmDelete() {
    if (!toDelete) return;
    setDeleting(true);
    const { error, response } = await api.DELETE("/media/{media_id}", {
      params: { path: { media_id: toDelete.id } },
    });
    setDeleting(false);
    if (!response.ok) setActionError(errorMessage(error, "Could not remove the media item."));
    setToDelete(null);
    await refresh();
  }

  return (
    <div className="stack">
      <PageHeader
        title="Media"
        description="Recorded video and audio. The original is never changed; a playback copy, speech audio, waveform and thumbnails are made from it and checked."
      />

      {canWrite ? (
        <section aria-label="Add media" className="stack" style={{ gap: 12 }}>
          <div className="dropzone">
            <div>
              <div style={{ fontWeight: 550 }}>Add a recording</div>
              <div className="subtle">
                {rule
                  ? `${rule.extensions.join(" ")} · up to ${formatBytes(rule.max_bytes)} and 4 hours`
                  : (policy.error ?? "Loading upload rules…")}
              </div>
            </div>
            <input
              ref={input}
              id="media-input"
              type="file"
              multiple
              accept={rule?.extensions.join(",")}
              disabled={!policy.data}
              className="visually-hidden"
              onChange={(e) => {
                uploadMedia(e.target.files, policy.data);
                e.target.value = "";
              }}
            />
            <button
              type="button"
              className="btn btn-primary"
              disabled={!policy.data}
              onClick={() => input.current?.click()}
            >
              Upload video or audio
            </button>
          </div>
          {available.length > 0 ? (
            <div className="row">
              <label htmlFor="existing-media" className="subtle">
                Or use an uploaded file
              </label>
              <select id="existing-media" value={chosenFile} onChange={(e) => setChosenFile(e.target.value)}>
                <option value="">Choose a file…</option>
                {available.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.filename}
                  </option>
                ))}
              </select>
              <button type="button" className="btn" disabled={!chosenFile} onClick={addExisting}>
                Add as media
              </button>
            </div>
          ) : null}
          {tasks.length > 0 ? (
            <ul className="upload-list" aria-label="Media being added">
              {tasks.map((task) => (
                <AddFileRow
                  key={task.key}
                  task={task}
                  onChanged={refresh}
                  onDismiss={() => setTasks((all) => all.filter((t) => t.key !== task.key))}
                  start={startMedia}
                  working="Processing"
                  result={mediaResult}
                />
              ))}
            </ul>
          ) : null}
        </section>
      ) : (
        <Notice tone="info">You have view-only access to this workspace, so you can’t add media.</Notice>
      )}

      {actionError ? <Notice tone="error">{actionError}</Notice> : null}
      {media.error ? <Notice tone="error">{media.error}</Notice> : null}

      <section aria-labelledby="media-heading">
        <h2 id="media-heading" className="visually-hidden">
          All media
        </h2>
        {media.loading ? (
          <p className="muted">Loading media…</p>
        ) : media.data && media.data.length > 0 ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">
                    <span className="visually-hidden">Preview</span>
                  </th>
                  <th scope="col">Recording</th>
                  <th scope="col">Status</th>
                  <th scope="col" className="num">
                    Length
                  </th>
                  <th scope="col">Format</th>
                  <th scope="col" className="num">
                    Size
                  </th>
                  <th scope="col">Added</th>
                  <th scope="col">
                    <span className="visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {media.data.map((m) => (
                  <tr key={m.id}>
                    <td className="media-thumb-cell">
                      {m.poster_url ? (
                        // eslint-disable-next-line @next/next/no-img-element -- short-lived signed URL
                        <img className="media-thumb" src={m.poster_url} alt="" />
                      ) : (
                        <div className="media-thumb media-thumb-empty" aria-hidden="true">
                          {m.kind === "audio" ? "♪" : ""}
                        </div>
                      )}
                    </td>
                    <td>
                      <Link href={`/media/${m.id}`}>{m.title}</Link>
                      {m.error ? <div className="subtle text-danger">{m.error}</div> : null}
                    </td>
                    <td>
                      <StatusBadge status={m.status} label={mediaStatusLabel(m.status)} />
                    </td>
                    <td className="num">{formatClock(m.duration_seconds)}</td>
                    <td>{describeMedia(m)}</td>
                    <td className="num">{formatBytes(m.size_bytes)}</td>
                    <td>{formatDate(m.created_at)}</td>
                    <td className="actions">
                      {canWrite ? (
                        <button
                          type="button"
                          className="btn btn-sm btn-ghost btn-danger"
                          onClick={() => setToDelete(m)}
                        >
                          Remove
                        </button>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="card">
            <Empty>No media yet. Upload a podcast, interview or stream recording to find clips in it.</Empty>
          </div>
        )}
      </section>

      <ConfirmDialog
        open={toDelete !== null}
        title="Remove this media item?"
        confirmLabel="Remove media"
        danger
        busy={deleting}
        onConfirm={confirmDelete}
        onClose={() => setToDelete(null)}
      >
        <strong>{toDelete?.title}</strong> and its playback copy, waveform and thumbnails will be removed. The original
        file stays in Files.
      </ConfirmDialog>
    </div>
  );
}
