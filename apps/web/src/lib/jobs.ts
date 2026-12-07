"use client";

import { useEffect, useState } from "react";

import type { JobOut } from "./api/types";
import { API_URL, accessToken } from "./session";

export const TERMINAL = new Set(["succeeded", "failed", "cancelled"]);

/**
 * Live job state over the API's server-sent events. Uses fetch (not EventSource) so the
 * bearer token goes in a header, never in a URL. Reconnects when the server ends a long
 * stream; stops when the job is finished or the component unmounts or is hidden.
 */
export function useJobStream(jobId: string | null | undefined): JobOut | null {
  const [state, setState] = useState<{ id: string; job: JobOut } | null>(null);

  useEffect(() => {
    if (!jobId) return;
    const controller = new AbortController();
    let done = false;

    async function run() {
      while (!done && !controller.signal.aborted) {
        const token = await accessToken();
        if (!token) return;
        try {
          const res = await fetch(`${API_URL}/jobs/${jobId}/events`, {
            headers: { Authorization: `Bearer ${token}`, Accept: "text/event-stream" },
            signal: controller.signal,
          });
          if (!res.ok || !res.body) return;
          const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
          let buffer = "";
          for (;;) {
            const { value, done: ended } = await reader.read();
            if (ended) break;
            buffer += value;
            let split: number;
            while ((split = buffer.indexOf("\n\n")) >= 0) {
              const raw = buffer.slice(0, split);
              buffer = buffer.slice(split + 2);
              const event = /^event: (.*)$/m.exec(raw)?.[1];
              const data = /^data: (.*)$/m.exec(raw)?.[1];
              if (event === "job" && data) {
                const next = JSON.parse(data) as JobOut;
                setState({ id: next.id, job: next });
                if (TERMINAL.has(next.status)) done = true;
              } else if (event === "gone") {
                done = true;
              }
            }
          }
        } catch {
          if (controller.signal.aborted) return;
          await new Promise((r) => setTimeout(r, 2000)); // network blip: back off, retry
        }
      }
    }

    void run();
    return () => controller.abort();
  }, [jobId]);

  return state && state.id === jobId ? state.job : null;
}

export function jobLabel(kind: string): string {
  const labels: Record<string, string> = {
    "file.inspect": "Inspect file",
    "ai.provider_test": "Provider check",
    "diagnostics.sleep": "Diagnostics",
  };
  return labels[kind] ?? kind;
}
