"use client";

import { useState } from "react";

import { Notice } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ChannelImportOut, ChannelMetric } from "@/lib/api/types";

const FIELDS = [
  { key: "video_id", label: "Video ID", help: "The column with each video's ID (YouTube Studio may call it “Content”)." },
  { key: "title", label: "Video title", help: "" },
  { key: "published", label: "Publish date", help: "Needed to compare videos at the same age." },
  { key: "duration", label: "Video length", help: "" },
  { key: "date", label: "Date (one row per video per day)", help: "Only for files with daily rows. Leave empty for a file of totals." },
] as const;

type FieldKey = (typeof FIELDS)[number]["key"];

/** Shows the file's columns and first rows; the user decides which column is which. Nothing is
 * guessed silently: suggestions come from the column names and are shown for review. */
export function ImportMapper({
  imp,
  metrics,
  onDone,
  onCancel,
}: {
  imp: ChannelImportOut;
  metrics: ChannelMetric[];
  onDone: (imp: ChannelImportOut) => void;
  onCancel: () => void;
}) {
  const [map, setMap] = useState<Record<string, string>>(imp.mapping);
  const [start, setStart] = useState(imp.period_start ?? "");
  const [end, setEnd] = useState(imp.period_end ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const daily = Boolean(map.date);

  function set(key: string, header: string) {
    setMap((m) => {
      const next = { ...m };
      if (header) next[key] = header;
      else delete next[key];
      return next;
    });
  }

  async function apply() {
    setBusy(true);
    setError(null);
    const get = (k: FieldKey) => map[k] || null;
    const chosen: Record<string, string> = {};
    for (const m of metrics) if (map[m.key]) chosen[m.key] = map[m.key];
    const { data, error: err } = await api.POST("/channel/imports/{import_id}/apply", {
      params: { path: { import_id: imp.id } },
      body: {
        mapping: {
          video_id: get("video_id"),
          title: get("title"),
          published: get("published"),
          duration: get("duration"),
          date: get("date"),
          metrics: chosen,
        },
        period_start: daily ? null : start || null,
        period_end: daily ? null : end || null,
      },
    });
    setBusy(false);
    if (data) onDone(data);
    else setError(errorMessage(err, "Could not import."));
  }

  const select = (key: string, label: string, help?: string) => (
    <div className="field" key={key}>
      <label className="label" htmlFor={`map-${key}`}>
        {label}
      </label>
      <select id={`map-${key}`} value={map[key] ?? ""} aria-describedby={help ? `map-${key}-help` : undefined} onChange={(e) => set(key, e.target.value)}>
        <option value="">Not in this file</option>
        {imp.headers.map((h) => (
          <option key={h} value={h}>
            {h}
          </option>
        ))}
      </select>
      {help ? (
        <span className="hint" id={`map-${key}-help`}>
          {help}
        </span>
      ) : null}
    </div>
  );

  return (
    <fieldset className="stack import-mapper" disabled={busy}>
      <legend>
        Match the columns of <strong>{imp.filename}</strong> ({imp.row_count} rows)
      </legend>
      <p className="subtle">
        YouTube doesn’t document the names of its export columns, so check each match. Suggestions come from the column names.
      </p>
      <div className="table-wrap">
        <table className="sample-table">
          <thead>
            <tr>
              {imp.headers.map((h) => (
                <th key={h} scope="col">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {imp.sample.map((row, i) => (
              <tr key={i}>
                {imp.headers.map((h, j) => (
                  <td key={h}>{row[j] ?? ""}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h3>Which video each row is about</h3>
      <div className="mapper-grid">{FIELDS.map((f) => select(f.key, f.label, f.help))}</div>
      <h3>Metrics</h3>
      <div className="mapper-grid">{metrics.map((m) => select(m.key, m.label))}</div>
      {!daily ? (
        <div className="stack" style={{ gap: 6 }}>
          <h3>Period these totals cover</h3>
          <p className="subtle">The date range selected in YouTube Studio when you exported. Totals from different periods are never compared.</p>
          <div className="row">
            <label className="field">
              <span className="label">From</span>
              <input type="date" value={start} onChange={(e) => setStart(e.target.value)} />
            </label>
            <label className="field">
              <span className="label">To</span>
              <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
            </label>
          </div>
        </div>
      ) : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      <div className="row">
        <button type="button" className="btn btn-primary" onClick={() => void apply()}>
          Import
        </button>
        <button type="button" className="btn" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </fieldset>
  );
}
