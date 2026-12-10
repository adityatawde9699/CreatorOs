"use client";

import { useState } from "react";

import { Notice } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ContentOut } from "@/lib/api/content-types";

const FORMATS = [
  { id: "markdown", label: "Markdown" },
  { id: "text", label: "Plain text" },
  { id: "docx", label: "Word (.docx)" },
] as const;

/** Download a ready draft; citations become numbered references to the source quotes. */
export function ExportButtons({ projectId, item }: { projectId: string; item: ContentOut }) {
  const [references, setReferences] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function download(format: (typeof FORMATS)[number]["id"]) {
    setBusy(true);
    setError(null);
    const {
      data,
      error: err,
      response,
    } = await api.GET("/projects/{project_id}/contents/{content_id}/export", {
      params: { path: { project_id: projectId, content_id: item.id }, query: { format, references } },
      parseAs: "blob",
    });
    setBusy(false);
    if (!data) {
      setError(errorMessage(err, "Could not export the draft."));
      return;
    }
    const name = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "")?.[1] ?? "draft";
    const url = URL.createObjectURL(data);
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    a.click();
    URL.revokeObjectURL(url);
  }

  if (item.status !== "ready") return null;
  return (
    <div className="stack" style={{ gap: 6 }}>
      <div className="row" role="group" aria-label="Export">
        <span className="subtle">Export:</span>
        {FORMATS.map((f) => (
          <button key={f.id} type="button" className="btn btn-sm" disabled={busy} onClick={() => void download(f.id)}>
            {f.label}
          </button>
        ))}
        <label className="row" style={{ gap: 4 }}>
          <input type="checkbox" checked={references} onChange={(e) => setReferences(e.target.checked)} />
          <span>Numbered references to the source quotes</span>
        </label>
      </div>
      {error ? <Notice tone="error">{error}</Notice> : null}
    </div>
  );
}
