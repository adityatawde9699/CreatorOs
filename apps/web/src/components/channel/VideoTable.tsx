"use client";

import { useState } from "react";

import type { ChannelOverview } from "@/lib/api/types";
import { formatClock } from "@/lib/format";

import { formatMetric, formatPeriod } from "./format";
import { LabelCells } from "./LabelCells";

/** The catalogue with the values of one period's totals. */
export function VideoTable({ data, canWrite, onChanged }: { data: ChannelOverview; canWrite: boolean; onChanged: () => void }) {
  const periods = [...new Set(data.totals.map((g) => `${g.period_start}|${g.period_end}`))];
  const [period, setPeriod] = useState(periods[0] ?? "");
  const shownMetrics = data.metrics.filter((m) =>
    data.totals.some((g) => g.metric === m.key && `${g.period_start}|${g.period_end}` === period),
  );
  const daily = data.videos.some((v) => v.daily_days > 0);
  const topics = [...new Set(data.videos.map((v) => v.topic).filter((t): t is string => Boolean(t)))].sort();
  return (
    <section className="card stack">
      <div className="card-header">
        <h2>Videos ({data.videos.length})</h2>
        {periods.length > 1 ? (
          <label className="row">
            <span className="label">Totals for</span>
            <select value={period} onChange={(e) => setPeriod(e.target.value)}>
              {periods.map((p) => {
                const [s, e] = p.split("|");
                return (
                  <option key={p} value={p}>
                    {formatPeriod(s, e)}
                  </option>
                );
              })}
            </select>
          </label>
        ) : periods.length === 1 ? (
          <span className="subtle">Totals for {formatPeriod(...(period.split("|") as [string, string]))}</span>
        ) : null}
      </div>
      <datalist id="channel-topics">
        {topics.map((t) => (
          <option key={t} value={t} />
        ))}
      </datalist>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">Video</th>
              <th scope="col">Published</th>
              <th scope="col" className="num">Length</th>
              <th scope="col">Topic</th>
              <th scope="col">Format</th>
              {shownMetrics.map((m) => (
                <th key={m.key} scope="col" className="num">
                  {m.label}
                </th>
              ))}
              {daily ? (
                <>
                  <th scope="col" className="num">Days of daily data</th>
                  <th scope="col" className="num">Views, first 7 days</th>
                  <th scope="col" className="num">Views, first 28 days</th>
                </>
              ) : null}
            </tr>
          </thead>
          <tbody>
            {data.videos.map((v) => {
              const values = Object.fromEntries(
                v.totals.filter((t) => `${t.period_start}|${t.period_end}` === period).map((t) => [t.metric, t.value]),
              );
              return (
                <tr key={v.id}>
                  <th scope="row">
                    {v.title ?? "Untitled"}
                    {v.external_id ? <div className="subtle mono">{v.external_id}</div> : null}
                  </th>
                  <td>{v.published_at ? formatPeriod(v.published_at, v.published_at) : "—"}</td>
                  <td className="num">{v.duration_seconds != null ? formatClock(v.duration_seconds) : "—"}</td>
                  <LabelCells video={v} formats={data.formats} canWrite={canWrite} onSaved={onChanged} />
                  {shownMetrics.map((m) => (
                    <td key={m.key} className="num">
                      {formatMetric(values[m.key], m.unit)}
                    </td>
                  ))}
                  {daily ? (
                    <>
                      <td className="num">{v.daily_days || "—"}</td>
                      <td className="num">{formatMetric(v.at_age["views@7"], "count")}</td>
                      <td className="num">{formatMetric(v.at_age["views@28"], "count")}</td>
                    </>
                  ) : null}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
