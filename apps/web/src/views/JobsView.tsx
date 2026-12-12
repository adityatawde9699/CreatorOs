"use client";

import { Fragment, useEffect, useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { Empty, Notice, PageHeader, Progress, StatusBadge, TestStrip } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { JobOut } from "@/lib/api/types";
import { formatDate, formatDuration } from "@/lib/format";
import { TERMINAL, jobLabel } from "@/lib/jobs";
import { must, useLoad } from "@/lib/useLoad";

const STATUSES = ["queued", "running", "succeeded", "failed", "cancelled"] as const;
type Status = (typeof STATUSES)[number];
const POLL_MS = 2000;

export function JobsView() {
  const { canWrite } = useAuth();
  const [status, setStatus] = useState<Status | "">("");
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const jobs = useLoad(
    async () =>
      must(
        await api.GET("/jobs", {
          params: { query: { limit: 100, ...(status ? { status } : {}) } },
        }),
        "jobs",
      ),
    `jobs:${status}`,
  );
  const reload = jobs.reload;
  const active = jobs.data?.some((j) => !TERMINAL.has(j.status)) ?? false;

  // Poll only while something is still queued or running.
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => void reload(), POLL_MS);
    return () => clearInterval(timer);
  }, [active, reload]);

  async function act(job: JobOut, action: "cancel" | "retry") {
    setBusy(job.id);
    setActionError(null);
    const path = { params: { path: { job_id: job.id } } };
    const { error, response } =
      action === "cancel"
        ? await api.POST("/jobs/{job_id}/cancel", path)
        : await api.POST("/jobs/{job_id}/retry", path);
    setBusy(null);
    if (!response.ok) setActionError(errorMessage(error, `Could not ${action} the job.`));
    await reload();
  }

  return (
    <div className="stack">
      <PageHeader
        title="Jobs"
        description="Background work in this workspace: file checks, provider checks, transcription, moment detection, rendering and AI drafts."
        actions={
          <label className="row" style={{ gap: 6 }}>
            <span className="label">Status</span>
            <select value={status} onChange={(e) => setStatus(e.target.value as Status | "")}>
              <option value="">All</option>
              {STATUSES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </label>
        }
      />
      {actionError ? <Notice tone="error">{actionError}</Notice> : null}
      {jobs.error ? <Notice tone="error">{jobs.error}</Notice> : null}
      {jobs.loading ? (
        <p className="muted">Loading jobs…</p>
      ) : jobs.data && jobs.data.length > 0 ? (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th scope="col">Job</th>
                <th scope="col">Status</th>
                <th scope="col">Progress</th>
                <th scope="col">Started</th>
                <th scope="col" className="num">
                  Duration
                </th>
                <th scope="col" className="num">
                  Attempts
                </th>
                <th scope="col">
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {jobs.data.map((job) => (
                <Fragment key={job.id}>
                  <tr>
                    <td>
                      <div>{jobLabel(job.kind)}</div>
                      <div className="subtle mono">{job.id.slice(0, 8)}</div>
                    </td>
                    <td>
                      <StatusBadge status={job.status} />
                      {job.cancel_requested && !TERMINAL.has(job.status) ? (
                        <div className="subtle">cancelling…</div>
                      ) : null}
                    </td>
                    <td>
                      {job.status === "running" ? (
                        <div>
                          <Progress value={job.progress} label={`${jobLabel(job.kind)} progress`} />
                          {job.step ? <div className="subtle">{job.step}</div> : null}
                        </div>
                      ) : job.status === "queued" && job.next_attempt_at ? (
                        <span className="subtle">retry at {formatDate(job.next_attempt_at)}</span>
                      ) : (
                        <TestStrip
                          value={job.status === "succeeded" ? 1 : job.progress}
                          state={job.status === "failed" ? "failed" : job.status === "cancelled" ? "rejected" : "done"}
                          label={job.status === "succeeded" ? "Done" : `Stopped at ${Math.round(job.progress * 100)}%`}
                        />
                      )}
                    </td>
                    <td>{formatDate(job.started_at)}</td>
                    <td className="num">{formatDuration(job.started_at, job.finished_at)}</td>
                    <td className="num">
                      {job.retry_count + 1} / {job.max_retries + 1}
                    </td>
                    <td className="actions">
                      {canWrite && !TERMINAL.has(job.status) && !job.cancel_requested ? (
                        <button
                          type="button"
                          className="btn btn-sm"
                          disabled={busy === job.id}
                          onClick={() => act(job, "cancel")}
                        >
                          Cancel
                        </button>
                      ) : null}
                      {canWrite && (job.status === "failed" || job.status === "cancelled") ? (
                        <button
                          type="button"
                          className="btn btn-sm"
                          disabled={busy === job.id}
                          onClick={() => act(job, "retry")}
                        >
                          Retry
                        </button>
                      ) : null}
                    </td>
                  </tr>
                  {job.error || job.output ? (
                    <tr>
                      <td colSpan={7} style={{ paddingTop: 0 }}>
                        {job.error ? (
                          <div style={{ color: "var(--danger)", fontSize: "0.85rem" }}>
                            {String(job.error.message ?? "Failed")}
                          </div>
                        ) : null}
                        {job.output ? (
                          <details>
                            <summary>Result</summary>
                            <pre>{JSON.stringify(job.output, null, 2)}</pre>
                          </details>
                        ) : null}
                      </td>
                    </tr>
                  ) : null}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="card">
          <Empty>{status ? `No ${status} jobs.` : "No jobs yet. Uploading a file starts one."}</Empty>
        </div>
      )}
    </div>
  );
}
