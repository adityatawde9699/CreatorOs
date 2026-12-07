"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { ConfirmDialog, Empty, Notice, PageHeader, Progress, StatusBadge } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { FileOut, UploadPolicy } from "@/lib/api/types";
import { formatBytes, formatDate } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";
import { UploadFailed, uploadFile } from "@/lib/upload";
import { must, useLoad } from "@/lib/useLoad";

interface UploadTask {
  key: string;
  file: File;
  progress: number;
  error: string | null;
  record: FileOut | null;
  controller: AbortController;
}

export function FilesView() {
  const { canWrite } = useAuth();
  const files = useLoad(async () => must(await api.GET("/files", { params: { query: { limit: 200 } } }), "files"), "files");
  const policy = useLoad(async () => must(await api.GET("/files/policy"), "upload rules"), "policy");
  const [tasks, setTasks] = useState<UploadTask[]>([]);
  const [dragging, setDragging] = useState(false);
  const [toDelete, setToDelete] = useState<FileOut | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const reloadFiles = files.reload;

  const update = useCallback((key: string, patch: Partial<UploadTask>) => {
    setTasks((all) => all.map((t) => (t.key === key ? { ...t, ...patch } : t)));
  }, []);

  function start(list: FileList | null, rules: UploadPolicy | undefined) {
    if (!list || list.length === 0) return;
    if (!rules) {
      // Never drop a selection silently.
      setActionError("Upload rules are still loading. Please try again in a moment.");
      return;
    }
    setActionError(null);
    for (const file of Array.from(list)) {
      const task: UploadTask = {
        key: `${file.name}-${file.size}-${crypto.randomUUID()}`,
        file,
        progress: 0,
        error: null,
        record: null,
        controller: new AbortController(),
      };
      setTasks((all) => [task, ...all]);
      uploadFile(file, rules, (p) => update(task.key, { progress: p }), task.controller.signal)
        .then((record) => {
          update(task.key, { record, progress: 1 });
          void reloadFiles();
        })
        .catch((err: unknown) => {
          update(task.key, {
            error: err instanceof UploadFailed ? err.message : "Upload failed.",
          });
          void reloadFiles();
        });
    }
  }

  const accept = policy.data?.purposes.flatMap((p) => p.extensions).join(",");

  async function confirmDelete() {
    if (!toDelete) return;
    setDeleting(true);
    const { error, response } = await api.DELETE("/files/{file_id}", {
      params: { path: { file_id: toDelete.id } },
    });
    setDeleting(false);
    if (!response.ok) setActionError(errorMessage(error, "Could not delete the file."));
    setToDelete(null);
    await files.reload();
  }

  async function download(file: FileOut) {
    setActionError(null);
    const { data, error } = await api.GET("/files/{file_id}/download", {
      params: { path: { file_id: file.id } },
    });
    if (!data) {
      setActionError(errorMessage(error, "Could not create a download link."));
      return;
    }
    window.location.assign(data.url); // short-lived link straight to storage
  }

  return (
    <div className="stack">
      <PageHeader
        title="Files"
        description="Source documents, media and images. Every upload is checked before it can be used."
      />

      {canWrite ? (
        <section aria-label="Upload files" className="stack" style={{ gap: 12 }}>
          <div
            className="dropzone"
            data-active={dragging}
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              start(e.dataTransfer.files, policy.data);
            }}
          >
            <div>
              <div style={{ fontWeight: 550 }}>Drop files here, or choose them</div>
              {policy.data ? (
                <ul className="subtle" style={{ margin: "4px 0 0", paddingLeft: 0, listStyle: "none" }}>
                  {policy.data.purposes.map((p) => (
                    <li key={p.purpose}>
                      <span style={{ textTransform: "capitalize" }}>{p.purpose}</span>: {p.extensions.join(" ")}{" "}
                      · up to {formatBytes(p.max_bytes)}
                    </li>
                  ))}
                </ul>
              ) : (
                <div className="subtle">{policy.error ?? "Loading upload rules…"}</div>
              )}
            </div>
            <input
              ref={input}
              id="file-input"
              type="file"
              multiple
              accept={accept}
              disabled={!policy.data}
              className="visually-hidden"
              onChange={(e) => {
                start(e.target.files, policy.data);
                e.target.value = "";
              }}
            />
            <button
              type="button"
              className="btn btn-primary"
              disabled={!policy.data}
              onClick={() => input.current?.click()}
            >
              Choose files
            </button>
          </div>
          {tasks.length > 0 ? (
            <ul className="upload-list" aria-label="Uploads in progress">
              {tasks.map((task) => (
                <UploadRow
                  key={task.key}
                  task={task}
                  onDone={reloadFiles}
                  onDismiss={() => setTasks((all) => all.filter((t) => t.key !== task.key))}
                />
              ))}
            </ul>
          ) : null}
        </section>
      ) : (
        <Notice tone="info">You have view-only access to this workspace, so you can’t upload files.</Notice>
      )}

      {actionError ? <Notice tone="error">{actionError}</Notice> : null}
      {files.error ? <Notice tone="error">{files.error}</Notice> : null}

      <section aria-labelledby="files-heading">
        <h2 id="files-heading" className="visually-hidden">
          All files
        </h2>
        {files.loading ? (
          <p className="muted">Loading files…</p>
        ) : files.data && files.data.length > 0 ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col">Kind</th>
                  <th scope="col" className="num">
                    Size
                  </th>
                  <th scope="col">Status</th>
                  <th scope="col">Uploaded</th>
                  <th scope="col">
                    <span className="visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {files.data.map((f) => (
                  <tr key={f.id}>
                    <td>
                      <div>{f.filename}</div>
                      {f.sha256 ? (
                        <div className="subtle mono" title={`SHA-256 ${f.sha256}`}>
                          sha256 {f.sha256.slice(0, 12)}…
                        </div>
                      ) : null}
                      {f.rejection_reason ? <div className="subtle" style={{ color: "var(--danger)" }}>{f.rejection_reason}</div> : null}
                    </td>
                    <td>{f.purpose}</td>
                    <td className="num">{formatBytes(f.size_bytes)}</td>
                    <td>
                      <StatusBadge status={f.status} />
                    </td>
                    <td>{formatDate(f.completed_at ?? f.created_at)}</td>
                    <td className="actions">
                      {f.status === "verified" ? (
                        <button type="button" className="btn btn-sm btn-ghost" onClick={() => download(f)}>
                          Download
                        </button>
                      ) : null}
                      {canWrite ? (
                        <button
                          type="button"
                          className="btn btn-sm btn-ghost btn-danger"
                          onClick={() => setToDelete(f)}
                        >
                          Delete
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
            <Empty>No files yet. Upload a paper, a script or a video to get started.</Empty>
          </div>
        )}
      </section>

      <ConfirmDialog
        open={toDelete !== null}
        title="Delete this file?"
        confirmLabel="Delete file"
        danger
        busy={deleting}
        onConfirm={confirmDelete}
        onClose={() => setToDelete(null)}
      >
        <strong>{toDelete?.filename}</strong> will be removed from storage. This can’t be undone.
      </ConfirmDialog>
    </div>
  );
}

function UploadRow({
  task,
  onDone,
  onDismiss,
}: {
  task: UploadTask;
  onDone: () => Promise<void>;
  onDismiss: () => void;
}) {
  const job = useJobStream(task.record?.inspect_job_id);
  const finished = job !== null && TERMINAL.has(job.status);
  useEffect(() => {
    if (finished) void onDone();
  }, [finished, onDone]);

  let status: React.ReactNode;
  if (task.error) {
    status = <span style={{ color: "var(--danger)" }}>{task.error}</span>;
  } else if (!task.record) {
    status = <Progress value={task.progress} label={`Uploading ${task.file.name}`} />;
  } else if (!job || !finished) {
    status = (
      <div className="row">
        <span className="subtle">{job?.step ?? "Waiting to inspect"}</span>
        <Progress value={job?.progress ?? 0} label={`Inspecting ${task.file.name}`} />
      </div>
    );
  } else if (job.status === "succeeded" && job.output?.status === "verified") {
    status = <StatusBadge status="verified" label="Verified" />;
  } else {
    const reason =
      (job.output?.reason as string | undefined) ?? (job.error?.message as string | undefined);
    status = (
      <span style={{ color: "var(--danger)" }}>
        {job.status === "succeeded" ? "Rejected" : "Inspection failed"}
        {reason ? `: ${reason}` : ""}
      </span>
    );
  }
  const active = !task.error && !finished;

  return (
    <li className="upload-item" aria-live="polite">
      <div>
        <div>{task.file.name}</div>
        <div className="subtle">{formatBytes(task.file.size)}</div>
      </div>
      <div className="row" style={{ justifyContent: "flex-end" }}>
        {status}
        {!task.record && !task.error ? (
          <button type="button" className="btn btn-sm" onClick={() => task.controller.abort()}>
            Cancel
          </button>
        ) : null}
        {!active ? (
          <button type="button" className="btn btn-sm btn-ghost" onClick={onDismiss} aria-label={`Dismiss ${task.file.name}`}>
            Dismiss
          </button>
        ) : null}
      </div>
    </li>
  );
}
