"use client";

import { useCallback } from "react";

import { type AddTask, AddFileRow } from "@/components/AddFileRow";
import { StatusBadge } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { JobOut } from "@/lib/api/types";

export type { AddTask };

/** A document being added as a source: upload, check, then indexing. */
export function AddSourceRow(props: { task: AddTask; onChanged: () => Promise<void>; onDismiss: () => void }) {
  const start = useCallback(async (fileId: string) => {
    const { data, error } = await api.POST("/sources", { body: { file_id: fileId } });
    if (!data) throw new Error(errorMessage(error, "Could not add the source."));
    return data.ingest_job_id ?? null;
  }, []);
  return <AddFileRow {...props} start={start} working="Indexing" result={sourceResult} />;
}

function sourceResult(job: JobOut) {
  if (job.output?.status === "ready") {
    return (
      <span className="row">
        <StatusBadge status="ready" label="Ready" />
        <span className="subtle">{String(job.output.chunks)} passages</span>
      </span>
    );
  }
  const state = String(job.output?.status ?? "failed");
  return (
    <StatusBadge
      status={state}
      label={state === "needs_ocr" ? "Needs OCR" : `Failed: ${String(job.output?.error ?? "")}`}
    />
  );
}
