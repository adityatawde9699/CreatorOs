"use client";

import { useEffect, useRef, useState } from "react";

import { Progress, StatusBadge } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { FileOut } from "@/lib/api/types";
import { formatBytes } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";

export interface AddTask {
  key: string;
  name: string;
  size: number | null;
  uploadProgress: number; // 1 when the file already exists
  uploadError: string | null;
  file: FileOut | null;
  controller: AbortController | null;
}

/** Upload (if needed) → inspection → create source → ingestion, each step shown live. */
export function AddSourceRow({
  task,
  onChanged,
  onDismiss,
}: {
  task: AddTask;
  onChanged: () => Promise<void>;
  onDismiss: () => void;
}) {
  const inspect = useJobStream(task.file?.status === "verified" ? null : task.file?.inspect_job_id);
  const verified = task.file?.status === "verified" || inspect?.output?.status === "verified";
  const inspectFailed =
    inspect !== null &&
    TERMINAL.has(inspect.status) &&
    !(inspect.status === "succeeded" && inspect.output?.status === "verified");

  const [sourceError, setSourceError] = useState<string | null>(null);
  const [ingestJob, setIngestJob] = useState<string | null>(null);
  const requested = useRef(false);
  const fileId = task.file?.id;

  useEffect(() => {
    if (!verified || !fileId || requested.current) return;
    requested.current = true;
    void (async () => {
      const { data, error } = await api.POST("/sources", { body: { file_id: fileId } });
      if (!data) {
        setSourceError(errorMessage(error, "Could not add the source."));
        return;
      }
      setIngestJob(data.ingest_job_id ?? null);
      await onChanged();
    })();
  }, [verified, fileId, onChanged]);

  const ingest = useJobStream(ingestJob);
  const ingested = ingest !== null && TERMINAL.has(ingest.status);
  useEffect(() => {
    if (ingested) void onChanged();
  }, [ingested, onChanged]);

  let status: React.ReactNode;
  const reason =
    (inspect?.output?.reason as string | undefined) ?? (inspect?.error?.message as string | undefined);
  if (task.uploadError) {
    status = <span className="text-danger">{task.uploadError}</span>;
  } else if (!task.file) {
    status = <Progress value={task.uploadProgress} label={`Uploading ${task.name}`} />;
  } else if (inspectFailed) {
    status = <span className="text-danger">Rejected{reason ? `: ${reason}` : ""}</span>;
  } else if (!verified) {
    status = (
      <div className="row">
        <span className="subtle">Checking file</span>
        <Progress value={inspect?.progress ?? 0} label={`Checking ${task.name}`} />
      </div>
    );
  } else if (sourceError) {
    status = <span className="text-danger">{sourceError}</span>;
  } else if (!ingest || !ingested) {
    status = (
      <div className="row">
        <span className="subtle">{ingest?.step ? `Indexing: ${ingest.step}` : "Waiting to index"}</span>
        <Progress value={ingest?.progress ?? 0} label={`Indexing ${task.name}`} />
      </div>
    );
  } else if (ingest.status === "succeeded" && ingest.output?.status === "ready") {
    status = (
      <span className="row">
        <StatusBadge status="ready" label="Ready" />
        <span className="subtle">{String(ingest.output.chunks)} passages</span>
      </span>
    );
  } else if (ingest.status === "succeeded") {
    const state = String(ingest.output?.status ?? "failed");
    status = (
      <StatusBadge
        status={state}
        label={state === "needs_ocr" ? "Needs OCR" : `Failed: ${String(ingest.output?.error ?? "")}`}
      />
    );
  } else {
    status = <span className="text-danger">Indexing failed: {ingest.error?.message as string}</span>;
  }
  const finished = Boolean(task.uploadError || inspectFailed || sourceError || ingested);

  return (
    <li className="upload-item" aria-live="polite">
      <div>
        <div>{task.name}</div>
        {task.size !== null ? <div className="subtle">{formatBytes(task.size)}</div> : null}
      </div>
      <div className="row" style={{ justifyContent: "flex-end" }}>
        {status}
        {task.controller && !task.file && !task.uploadError ? (
          <button type="button" className="btn btn-sm" onClick={() => task.controller?.abort()}>
            Cancel
          </button>
        ) : null}
        {finished ? (
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={onDismiss}
            aria-label={`Dismiss ${task.name}`}
          >
            Dismiss
          </button>
        ) : null}
      </div>
    </li>
  );
}
