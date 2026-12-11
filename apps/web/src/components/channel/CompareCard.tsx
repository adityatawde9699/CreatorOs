"use client";

import { useState } from "react";

import { Notice } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ChannelOverview } from "@/lib/api/types";
import { useLoad } from "@/lib/useLoad";

import { formatMetric, formatPeriod } from "./format";

type By = "topic" | "format" | "length";

/** One metric per topic, format or length, as median and middle half with n per group. */
export function CompareCard({ data, version }: { data: ChannelOverview; version: number }) {
  const periods = [...new Set(data.totals.map((g) => `${g.period_start}|${g.period_end}`))];
  const ages = [...new Set(data.ages.filter((g) => g.spread.n > 0).map((g) => `age|${g.age_days}`))];
  const bases = [...periods, ...ages];
  const [by, setBy] = useState<By>("topic");
  const [basis, setBasis] = useState(bases[0] ?? "");
  const available = data.metrics.filter((m) =>
    basis.startsWith("age|")
      ? data.ages.some((g) => g.metric === m.key && `age|${g.age_days}` === basis)
      : data.totals.some((g) => g.metric === m.key && `${g.period_start}|${g.period_end}` === basis),
  );
  const [metric, setMetric] = useState("views");
  const chosen = available.find((m) => m.key === metric) ?? available[0];

  const result = useLoad(
    async () => {
      if (!chosen || !basis) return null;
      const [a, b] = basis.split("|");
      const query =
        a === "age"
          ? { by, metric: chosen.key, age_days: Number(b) as 7 | 28 }
          : { by, metric: chosen.key, period_start: a, period_end: b };
      const { data: out, error } = await api.GET("/channel/compare", { params: { query } });
      if (!out) throw new Error(errorMessage(error, "Could not compare."));
      return out;
    },
    `compare-${by}-${chosen?.key}-${basis}-${version}`,
  );
  if (!bases.length || !chosen) return null;
  const c = result.data;
  const label = { topic: "Topic", format: "Format", length: "Length" }[by];

  return (
    <section className="card stack">
      <div>
        <h2>Compare by category</h2>
        <p className="muted">
          How a metric differs between topics, formats or lengths. Only videos measured on the same basis are compared. Groups under {data.min_n} videos show no summary.
        </p>
      </div>
      <div className="row compare-controls">
        <label className="field">
          <span className="label">Group by</span>
          <select value={by} onChange={(e) => setBy(e.target.value as By)}>
            <option value="topic">Topic</option>
            <option value="format">Format</option>
            <option value="length">Length</option>
          </select>
        </label>
        <label className="field">
          <span className="label">Metric</span>
          <select value={chosen.key} onChange={(e) => setMetric(e.target.value)}>
            {available.map((m) => (
              <option key={m.key} value={m.key}>
                {m.label}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span className="label">Basis</span>
          <select value={basis} onChange={(e) => setBasis(e.target.value)}>
            {periods.map((p) => {
              const [s, e] = p.split("|");
              return (
                <option key={p} value={p}>
                  Totals for {formatPeriod(s, e)}
                </option>
              );
            })}
            {ages.map((a) => (
              <option key={a} value={a}>
                First {a.split("|")[1]} days after publishing
              </option>
            ))}
          </select>
        </label>
      </div>
      {result.error ? <Notice tone="error">{result.error}</Notice> : null}
      {c ? (
        c.groups.length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">{label}</th>
                  <th scope="col" className="num">Videos (n)</th>
                  <th scope="col" className="num">Median</th>
                  <th scope="col" className="num">Middle half</th>
                </tr>
              </thead>
              <tbody>
                {c.groups.map((g) => (
                  <tr key={g.label}>
                    <th scope="row">{g.label}</th>
                    <td className="num">{g.spread.n}</td>
                    {g.spread.enough ? (
                      <>
                        <td className="num">{formatMetric(g.spread.median, chosen.unit)}</td>
                        <td className="num">
                          {formatMetric(g.spread.p25, chosen.unit)} – {formatMetric(g.spread.p75, chosen.unit)}
                        </td>
                      </>
                    ) : (
                      <td colSpan={2} className="subtle">
                        Not enough data (needs {c.min_n})
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="subtle">No {label.toLowerCase()} labels on these videos yet.</p>
        )
      ) : null}
      {c && c.unlabelled ? (
        <p className="subtle">
          {c.unlabelled} of {c.videos} videos have no {label.toLowerCase()} and are left out.
        </p>
      ) : null}
      <p className="subtle">
        Differences between groups describe your past videos; they don’t show that a topic or format causes more views, and small groups vary a lot.
      </p>
    </section>
  );
}
