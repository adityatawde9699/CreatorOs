"use client";

import { useState } from "react";

import { api, errorMessage } from "@/lib/api/client";
import type { ChannelVideo } from "@/lib/api/types";

/** Topic and format of one video, editable in place. AI suggestions are marked until a person
 * changes them. */
export function LabelCells({
  video,
  formats,
  canWrite,
  onSaved,
}: {
  video: ChannelVideo;
  formats: string[];
  canWrite: boolean;
  onSaved: () => void;
}) {
  const [topic, setTopic] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function save(fields: ("topic" | "format")[], body: { topic?: string | null; format?: string | null }) {
    setBusy(true);
    setError(null);
    const { error: err } = await api.PATCH("/channel/videos/{video_id}", {
      params: { path: { video_id: video.id } },
      body: { ...body, fields },
    });
    setBusy(false);
    if (err) setError(errorMessage(err, "Could not save."));
    else {
      setTopic(null);
      onSaved();
    }
  }

  const ai = (source: string | null | undefined) =>
    source === "ai" ? (
      <span className="badge badge-info" title={`Suggested by ${video.labels_model ?? "AI"} from the title only`}>
        AI
      </span>
    ) : null;

  if (!canWrite)
    return (
      <>
        <td>
          {video.topic ?? "—"} {ai(video.topic_source)}
        </td>
        <td>
          {video.format ?? "—"} {ai(video.format_source)}
        </td>
      </>
    );
  const name = video.title ?? "this video";
  return (
    <>
      <td>
        <div className="row label-cell">
          <input
            type="text"
            list="channel-topics"
            aria-label={`Topic of ${name}`}
            value={topic ?? video.topic ?? ""}
            disabled={busy}
            onChange={(e) => setTopic(e.target.value)}
            onBlur={() => {
              if (topic === null || topic === (video.topic ?? "")) return;
              void save(["topic"], { topic: topic.trim() || null });
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter") e.currentTarget.blur();
              if (e.key === "Escape") setTopic(null);
            }}
          />
          {topic === null ? ai(video.topic_source) : null}
        </div>
        {error ? <div className="error-text">{error}</div> : null}
      </td>
      <td>
        <div className="row label-cell">
          <select
            aria-label={`Format of ${name}`}
            value={video.format ?? ""}
            disabled={busy}
            onChange={(e) => void save(["format"], { format: e.target.value || null })}
          >
            <option value="">Not set</option>
            {formats.map((f) => (
              <option key={f}>{f}</option>
            ))}
          </select>
          {ai(video.format_source)}
        </div>
      </td>
    </>
  );
}
