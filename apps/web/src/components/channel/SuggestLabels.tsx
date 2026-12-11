"use client";

import { useEffect, useState } from "react";

import { Notice, Progress } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ChannelOverview } from "@/lib/api/types";
import { TERMINAL, useJobStream } from "@/lib/jobs";

/** Ask the AI model for topics and formats of unlabelled videos, from titles only. */
export function SuggestLabels({ data, onDone }: { data: ChannelOverview; onDone: () => void }) {
  const [jobId, setJobId] = useState<string | null>(data.channel?.label_job_id ?? null);
  const [error, setError] = useState<string | null>(null);
  const job = useJobStream(jobId);
  const finished = job !== null && TERMINAL.has(job.status);
  const running = jobId !== null && !finished;
  const failure = job?.status === "failed" ? String(job.error?.message ?? "Suggesting labels failed.") : null;
  useEffect(() => {
    if (finished) onDone();
  }, [finished, onDone]);
  const todo = data.channel?.unlabelled ?? 0;

  async function start() {
    setError(null);
    const { data: out, error: err } = await api.POST("/channel/labels/suggest");
    if (out) setJobId(out.job_id);
    else setError(errorMessage(err, "Could not start."));
  }

  return (
    <div className="stack" style={{ gap: 8 }}>
      {running ? (
        <Progress value={job?.progress ?? 0} label={job?.step ?? "Suggesting topics and formats"} />
      ) : todo ? (
        <div className="row">
          <button type="button" className="btn" onClick={() => void start()}>
            Suggest topics and formats with AI ({todo} video{todo === 1 ? "" : "s"})
          </button>
          <span className="subtle">From titles only; marked “AI” until you change them. Your own labels are never replaced.</span>
        </div>
      ) : null}
      {error ?? failure ? <Notice tone="error">{error ?? failure}</Notice> : null}
    </div>
  );
}
