"use client";

import { useEffect, useRef, useState } from "react";

import { Progress } from "@/components/ui";
import type { FileOut, JobOut } from "@/lib/api/types";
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

/**
 * Upload (if needed) → inspection → create the item → its processing job, each step shown live.
 * `start` creates the item and returns its job id (or throws an Error with a readable message).
 */
export function AddFileRow({
  task,
  onChanged,
  onDismiss,
  start,
  working,
  result,
}: {
  task: AddTask;
  onChanged: () => Promise<void>;
  onDismiss: () => void;
  start: (fileId: string) => Promise<string | null>;
  working: string;
  result: (job: JobOut) => React.ReactNode;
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
      try {
        setIngestJob(await start(fileId));
      } catch (err) {
        setSourceError(err instanceof Error ? err.message : "Could not add the file.");
        return;
      }
      await onChanged();
    })();
  }, [verified, fileId, onChanged, start]);

  const ingest = useJobStream(ingestJob);
  const ingested = ingest !== null && TERMINAL.has(ingest.status);
  useEffect(() => {
    if (ingested) void onChanged();
  }, [ingested, onChanged]);

  let status: React.ReactNode;
  const reason = (inspect?.output?.reason as string | undefined) ?? (inspect?.error?.message as string | undefined);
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
        <span className="subtle">
          {ingest?.step ? `${working}: ${ingest.step}` : `Waiting: ${working.toLowerCase()}`}
        </span>
        <Progress value={ingest?.progress ?? 0} label={`${working} ${task.name}`} />
      </div>
    );
  } else if (ingest.status === "succeeded") {
    status = result(ingest);
  } else {
    status = (
      <span className="text-danger">
        {ingest.status === "cancelled" ? "Cancelled" : `Failed: ${String(ingest.error?.message ?? "")}`}
      </span>
    );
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
