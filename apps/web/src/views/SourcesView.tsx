"use client";

import Link from "next/link";
import { useCallback, useRef, useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { type AddTask, AddSourceRow } from "@/components/sources/AddSourceRow";
import { SourceSearch } from "@/components/sources/SourceSearch";
import { ConfirmDialog, Empty, Notice, PageHeader, StatusBadge } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { SourceOut, UploadPolicy } from "@/lib/api/types";
import { formatDate, formatInt } from "@/lib/format";
import { sourceStatusLabel } from "@/lib/sources";
import { UploadFailed, uploadFile } from "@/lib/upload";
import { must, useLoad } from "@/lib/useLoad";

export function SourcesView() {
  const { canWrite } = useAuth();
  const sources = useLoad(async () => must(await api.GET("/sources"), "sources"), "sources");
  const policy = useLoad(async () => must(await api.GET("/files/policy"), "upload rules"), "policy");
  const documents = useLoad(
    async () =>
      must(
        await api.GET("/files", {
          params: { query: { purpose: "document", status: "verified", limit: 200 } },
        }),
        "documents",
      ),
    "documents",
  );
  const [tasks, setTasks] = useState<AddTask[]>([]);
  const [chosenFile, setChosenFile] = useState("");
  const [toDelete, setToDelete] = useState<SourceOut | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const reloadSources = sources.reload;
  const reloadDocuments = documents.reload;

  const refresh = useCallback(async () => {
    await Promise.all([reloadSources(), reloadDocuments()]);
  }, [reloadSources, reloadDocuments]);

  const update = useCallback((key: string, patch: Partial<AddTask>) => {
    setTasks((all) => all.map((t) => (t.key === key ? { ...t, ...patch } : t)));
  }, []);

  const documentRule = policy.data?.purposes.find((p) => p.purpose === "document");
  const usedFiles = new Set(sources.data?.map((s) => s.file_id));
  const available = documents.data?.filter((f) => !usedFiles.has(f.id)) ?? [];

  function uploadDocuments(list: FileList | null, rules: UploadPolicy | undefined) {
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
    const { error, response } = await api.DELETE("/sources/{source_id}", {
      params: { path: { source_id: toDelete.id } },
    });
    setDeleting(false);
    if (!response.ok) setActionError(errorMessage(error, "Could not remove the source."));
    setToDelete(null);
    await refresh();
  }

  return (
    <div className="stack">
      <PageHeader
        title="Sources"
        description="Documents turned into searchable evidence. Every passage keeps its section and page, so anything written from it can be traced back."
      />

      {canWrite ? (
        <section aria-label="Add sources" className="stack" style={{ gap: 12 }}>
          <div className="dropzone">
            <div>
              <div style={{ fontWeight: 550 }}>Add a document</div>
              <div className="subtle">
                {documentRule
                  ? `${documentRule.extensions.join(" ")} · scanned PDFs need OCR, which isn't available yet`
                  : (policy.error ?? "Loading upload rules…")}
              </div>
            </div>
            <input
              ref={input}
              id="source-input"
              type="file"
              multiple
              accept={documentRule?.extensions.join(",")}
              disabled={!policy.data}
              className="visually-hidden"
              onChange={(e) => {
                uploadDocuments(e.target.files, policy.data);
                e.target.value = "";
              }}
            />
            <button
              type="button"
              className="btn btn-primary"
              disabled={!policy.data}
              onClick={() => input.current?.click()}
            >
              Upload documents
            </button>
          </div>
          {available.length > 0 ? (
            <div className="row">
              <label htmlFor="existing-file" className="subtle">
                Or use an uploaded document
              </label>
              <select id="existing-file" value={chosenFile} onChange={(e) => setChosenFile(e.target.value)}>
                <option value="">Choose a file…</option>
                {available.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.filename}
                  </option>
                ))}
              </select>
              <button type="button" className="btn" disabled={!chosenFile} onClick={addExisting}>
                Add as source
              </button>
            </div>
          ) : null}
          {tasks.length > 0 ? (
            <ul className="upload-list" aria-label="Sources being added">
              {tasks.map((task) => (
                <AddSourceRow
                  key={task.key}
                  task={task}
                  onChanged={refresh}
                  onDismiss={() => setTasks((all) => all.filter((t) => t.key !== task.key))}
                />
              ))}
            </ul>
          ) : null}
        </section>
      ) : (
        <Notice tone="info">You have view-only access to this workspace, so you can’t add sources.</Notice>
      )}

      {actionError ? <Notice tone="error">{actionError}</Notice> : null}
      {sources.error ? <Notice tone="error">{sources.error}</Notice> : null}

      <section aria-labelledby="sources-heading">
        <h2 id="sources-heading" className="visually-hidden">
          All sources
        </h2>
        {sources.loading ? (
          <p className="muted">Loading sources…</p>
        ) : sources.data && sources.data.length > 0 ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">Source</th>
                  <th scope="col">Status</th>
                  <th scope="col" className="num">
                    Pages
                  </th>
                  <th scope="col" className="num">
                    Sections
                  </th>
                  <th scope="col" className="num">
                    Passages
                  </th>
                  <th scope="col">Added</th>
                  <th scope="col">
                    <span className="visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {sources.data.map((s) => (
                  <tr key={s.id}>
                    <td>
                      <Link href={`/sources/${s.id}`}>{s.title}</Link>
                      {s.error ? <div className="subtle text-danger">{s.error}</div> : null}
                      {s.warnings.map((w) => (
                        <div key={w} className="subtle">
                          {w}
                        </div>
                      ))}
                    </td>
                    <td>
                      <StatusBadge status={s.status} label={sourceStatusLabel(s.status)} />
                    </td>
                    <td className="num">{s.page_count ?? "—"}</td>
                    <td className="num">{formatInt(s.section_count)}</td>
                    <td className="num">{formatInt(s.chunk_count)}</td>
                    <td>{formatDate(s.created_at)}</td>
                    <td className="actions">
                      {canWrite ? (
                        <button
                          type="button"
                          className="btn btn-sm btn-ghost btn-danger"
                          onClick={() => setToDelete(s)}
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
            <Empty>No sources yet. Add a paper, report or article to build your evidence base.</Empty>
          </div>
        )}
      </section>

      {sources.data?.some((s) => s.status === "ready") ? <SourceSearch /> : null}

      <ConfirmDialog
        open={toDelete !== null}
        title="Remove this source?"
        confirmLabel="Remove source"
        danger
        busy={deleting}
        onConfirm={confirmDelete}
        onClose={() => setToDelete(null)}
      >
        <strong>{toDelete?.title}</strong> and its indexed passages will be removed. The uploaded file
        stays in Files.
      </ConfirmDialog>
    </div>
  );
}
