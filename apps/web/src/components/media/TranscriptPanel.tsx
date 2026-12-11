"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { TranscriptSegmentRow } from "@/components/media/TranscriptSegment";
import { Notice, Progress, StatusBadge } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { TranscriptPage } from "@/lib/api/types";
import { formatClock, formatDate, formatInt } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";
import { mediaStatusLabel } from "@/lib/media";
import { useLoad } from "@/lib/useLoad";

const LANGUAGES: [string, string][] = [
  ["", "Detect automatically"],
  ["en", "English"],
  ["hi", "Hindi"],
  ["es", "Spanish"],
  ["pt", "Portuguese"],
  ["fr", "French"],
  ["de", "German"],
  ["it", "Italian"],
  ["ja", "Japanese"],
  ["ko", "Korean"],
  ["zh", "Chinese"],
  ["ar", "Arabic"],
  ["ru", "Russian"],
];
const EXPORTS = [
  ["srt", "SRT"],
  ["vtt", "WebVTT"],
  ["txt", "Text"],
] as const;

/** The item's transcript, synced with the player: follow along, jump, correct, export. */
export function TranscriptPanel({
  mediaId,
  time,
  canWrite,
  onSeek,
}: {
  mediaId: string;
  time: number;
  canWrite: boolean;
  onSeek: (seconds: number) => void;
}) {
  const path = useMemo(() => ({ media_id: mediaId }), [mediaId]);
  const loaded = useLoad<TranscriptPage | null>(async () => {
    const { data, response } = await api.GET("/media/{media_id}/transcript", { params: { path } });
    if (data) return data;
    if (response.status === 404) return null;
    throw new Error("Could not load the transcript.");
  }, `transcript-${mediaId}`);
  const transcript = loaded.data;
  const load = loaded.reload;
  const [error, setError] = useState<string | null>(null);
  const [language, setLanguage] = useState("");
  const [filter, setFilter] = useState("");
  const [follow, setFollow] = useState(true);
  const [confirmReplace, setConfirmReplace] = useState(false);
  const list = useRef<HTMLOListElement>(null);

  const running = transcript && (transcript.status === "queued" || transcript.status === "processing");
  const job = useJobStream(running ? transcript.job_id : null);
  useEffect(() => {
    if (job && TERMINAL.has(job.status)) void load();
  }, [job, load]);

  const segments = useMemo(() => (transcript?.status === "ready" ? transcript.segments : []), [transcript]);
  const active = segments.findIndex((s) => time >= s.start_seconds && time < s.end_seconds + 0.3);
  useEffect(() => {
    if (!follow || active < 0 || !list.current) return;
    const el = list.current.querySelector<HTMLElement>(`[data-ordinal="${segments[active].ordinal}"]`);
    if (!el) return;
    const box = list.current;
    if (el.offsetTop < box.scrollTop || el.offsetTop > box.scrollTop + box.clientHeight - el.offsetHeight) {
      box.scrollTo({ top: el.offsetTop - box.clientHeight / 3, behavior: "smooth" });
    }
  }, [active, follow, segments]);

  async function start(replace: boolean) {
    setError(null);
    setConfirmReplace(false);
    const { data, error: err } = await api.POST("/media/{media_id}/transcript", {
      params: { path },
      body: { language: language || null, replace_edits: replace },
    });
    if (!data) {
      const message = errorMessage(err, "Could not start transcription.");
      if (message.includes("manual corrections")) setConfirmReplace(true);
      else setError(message);
      return;
    }
    await load();
  }

  async function save(segmentId: string, text: string, speaker: string | null): Promise<string | null> {
    const { data, error: err } = await api.PATCH("/media/{media_id}/transcript/segments/{segment_id}", {
      params: { path: { ...path, segment_id: segmentId } },
      body: { text, speaker, set_speaker: true },
    });
    if (!data) return errorMessage(err, "Could not save.");
    await load();
    return null;
  }

  async function download(format: "srt" | "vtt" | "txt") {
    const { data, response } = await api.GET("/media/{media_id}/transcript/export", {
      params: { path, query: { format } },
      parseAs: "blob",
    });
    if (!data) {
      setError("Could not export the transcript.");
      return;
    }
    const name =
      /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "")?.[1] ?? `transcript.${format}`;
    const url = URL.createObjectURL(data);
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    a.click();
    URL.revokeObjectURL(url);
  }

  const needle = filter.trim().toLowerCase();
  const shown = needle ? segments.filter((s) => s.text.toLowerCase().includes(needle)) : segments;

  const startForm = canWrite ? (
    <div className="row" style={{ alignItems: "flex-end" }}>
      <div className="field">
        <label htmlFor="asr-language">Spoken language</label>
        <select id="asr-language" value={language} onChange={(e) => setLanguage(e.target.value)}>
          {LANGUAGES.map(([code, label]) => (
            <option key={code} value={code}>
              {label}
            </option>
          ))}
        </select>
      </div>
      <button type="button" className="btn btn-primary" onClick={() => void start(false)}>
        {transcript ? "Transcribe again" : "Transcribe"}
      </button>
    </div>
  ) : null;

  return (
    <section className="card stack" aria-labelledby="transcript-heading">
      <div className="card-header">
        <h2 id="transcript-heading">Transcript</h2>
        {transcript ? <StatusBadge status={transcript.status} label={mediaStatusLabel(transcript.status)} /> : null}
      </div>
      {(error ?? loaded.error) ? <Notice tone="error">{error ?? loaded.error}</Notice> : null}
      {confirmReplace ? (
        <Notice tone="warn">
          This transcript has manual corrections; transcribing again replaces them.{" "}
          <button type="button" className="btn btn-sm btn-danger" onClick={() => void start(true)}>
            Replace corrections
          </button>{" "}
          <button type="button" className="btn btn-sm btn-ghost" onClick={() => setConfirmReplace(false)}>
            Keep them
          </button>
        </Notice>
      ) : null}
      {transcript === undefined ? <p className="muted">Loading the transcript…</p> : null}
      {transcript === null ? (
        <>
          <p className="muted">
            No transcript yet. It uses the workspace’s transcription provider (Settings → AI providers); the page shows
            where the audio was processed.
          </p>
          {startForm}
        </>
      ) : null}
      {transcript && running ? (
        <div className="row" aria-live="polite">
          <span className="subtle">{job?.step ? `Transcribing: ${job.step}` : "Waiting to transcribe"}</span>
          <Progress value={job?.progress ?? 0} label="Transcribing" />
        </div>
      ) : null}
      {transcript?.status === "failed" ? (
        <>
          <Notice tone="error">{transcript.error ?? "Transcription failed."}</Notice>
          {startForm}
        </>
      ) : null}
      {transcript?.status === "ready" ? (
        <>
          <p className="subtle">
            {formatInt(transcript.word_count)} words in {formatInt(transcript.segment_count)} segments · language{" "}
            {transcript.language ?? "unknown"}
            {transcript.requested_language ? " (chosen)" : " (detected)"} · {transcript.model} via{" "}
            {transcript.provider_name}. Audio went to: <strong>{transcript.data_destination}</strong>.
            {transcript.diarized
              ? ""
              : " No speaker labels: this provider doesn’t identify speakers; add them by editing."}
            {transcript.edited_at ? ` Corrected ${formatDate(transcript.edited_at)}.` : ""}
          </p>
          <div className="row">
            <label className="visually-hidden" htmlFor="transcript-filter">
              Find in transcript
            </label>
            <input
              id="transcript-filter"
              type="search"
              placeholder="Find in transcript"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              style={{ maxWidth: 260 }}
            />
            <label className="check">
              <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />
              Follow playback
            </label>
            <span className="row" role="group" aria-label="Export transcript" style={{ marginLeft: "auto" }}>
              {EXPORTS.map(([f, label]) => (
                <button key={f} type="button" className="btn btn-sm" onClick={() => void download(f)}>
                  {label}
                </button>
              ))}
            </span>
          </div>
          {needle ? (
            <span className="subtle">
              {shown.length} of {segments.length} segments match.
            </span>
          ) : null}
          <ol ref={list} className="segments" aria-label="Transcript segments">
            {shown.map((s) => (
              <TranscriptSegmentRow
                key={`${s.id}-${s.text}-${s.speaker ?? ""}`}
                seg={s}
                active={segments[active]?.id === s.id}
                time={time}
                canEdit={canWrite}
                onSeek={onSeek}
                onSave={(text, speaker) => save(s.id, text, speaker)}
              />
            ))}
          </ol>
          <span className="subtle">
            Dotted words are ones the model was less sure of. {formatClock(transcript.duration_seconds)} of audio.
          </span>
          {startForm}
        </>
      ) : null}
    </section>
  );
}
