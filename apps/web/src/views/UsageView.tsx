"use client";

import { useState } from "react";

import { Empty, Notice, PageHeader } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { UsageGroup } from "@/lib/api/types";
import { formatBytes, formatInt, formatUsd } from "@/lib/format";
import { must, useLoad } from "@/lib/useLoad";

function currentMonth(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
}

function monthName(month: string): string {
  const [y, m] = month.split("-").map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString(undefined, { month: "long", year: "numeric" });
}

const CAPABILITY: Record<string, string> = {
  llm: "Language model",
  embedding: "Embeddings",
  transcription: "Transcription",
  image: "Images",
  storage: "Storage",
  media: "Media processing",
};

function units(group: UsageGroup): string {
  if (group.units === null || group.units === undefined) return "—";
  const n = Number(group.units);
  if (group.unit_type === "bytes") return formatBytes(n);
  return `${formatInt(n)}${group.unit_type ? ` ${group.unit_type.replace(/_/g, " ")}` : ""}`;
}

export function UsageView() {
  const [month, setMonth] = useState(currentMonth);
  const usage = useLoad(
    async () => must(await api.GET("/usage/summary", { params: { query: { month } } }), "usage"),
    month,
  );
  const data = usage.data;
  const calls = data?.groups.reduce((n, g) => n + g.calls, 0) ?? 0;
  const failed = data?.groups.reduce((n, g) => n + g.failed_calls, 0) ?? 0;

  return (
    <div className="stack">
      <PageHeader
        title="Usage"
        description="Provider calls, tokens, storage and estimated cost, computed from this workspace’s usage records."
        actions={
          <label className="row" style={{ gap: 6 }}>
            <span className="label">Month</span>
            <input type="month" value={month} max={currentMonth()} onChange={(e) => e.target.value && setMonth(e.target.value)} />
          </label>
        }
      />
      {usage.error ? <Notice tone="error">{usage.error}</Notice> : null}
      {data ? (
        <>
          <div className="stats">
            <div className="stat">
              <div className="subtle">Estimated AI cost</div>
              <div className="stat-value">{formatUsd(data.total_cost_usd_estimate)}</div>
              <div className="subtle">
                {data.monthly_ai_budget_usd !== null
                  ? `Monthly limit ${formatUsd(data.monthly_ai_budget_usd)}`
                  : "No monthly limit"}
              </div>
            </div>
            <div className="stat">
              <div className="subtle">Recorded operations</div>
              <div className="stat-value">{formatInt(calls)}</div>
              <div className="subtle">{formatInt(failed)} failed</div>
            </div>
            <div className="stat">
              <div className="subtle">AI calls with unknown cost</div>
              <div className="stat-value">{formatInt(data.calls_with_unknown_cost)}</div>
              <div className="subtle">No price configured for the model</div>
            </div>
          </div>
          {data.groups.length > 0 ? (
            <div className="table-wrap">
              <table>
                <caption className="visually-hidden">Usage for {monthName(data.month)}, by provider and model</caption>
                <thead>
                  <tr>
                    <th scope="col">What</th>
                    <th scope="col">Provider · model</th>
                    <th scope="col" className="num">Calls</th>
                    <th scope="col" className="num">Failed</th>
                    <th scope="col" className="num">Cache hits</th>
                    <th scope="col" className="num">Input tokens</th>
                    <th scope="col" className="num">Cached input</th>
                    <th scope="col" className="num">Output tokens</th>
                    <th scope="col" className="num">Other units</th>
                    <th scope="col" className="num">Est. cost</th>
                  </tr>
                </thead>
                <tbody>
                  {data.groups.map((g) => (
                    <tr key={`${g.capability}-${g.provider}-${g.model}-${g.unit_type}`}>
                      <td>{CAPABILITY[g.capability] ?? g.capability}</td>
                      <td>
                        {g.provider}
                        {g.model ? <span className="mono subtle"> · {g.model}</span> : null}
                      </td>
                      <td className="num">{formatInt(g.calls)}</td>
                      <td className="num">{formatInt(g.failed_calls)}</td>
                      <td className="num">{formatInt(g.cache_hits)}</td>
                      <td className="num">{formatInt(g.input_tokens)}</td>
                      <td className="num">{formatInt(g.cached_input_tokens)}</td>
                      <td className="num">{formatInt(g.output_tokens)}</td>
                      <td className="num">{units(g)}</td>
                      <td className="num">
                        {formatUsd(g.cost_usd_estimate)}
                        {g.calls_with_unknown_cost > 0 ? (
                          <div className="subtle">+{g.calls_with_unknown_cost} unpriced</div>
                        ) : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="card">
              <Empty>No usage recorded in {monthName(data.month)}.</Empty>
            </div>
          )}
          <p className="subtle">{data.note}</p>
        </>
      ) : usage.loading ? (
        <p className="muted">Loading usage…</p>
      ) : null}
    </div>
  );
}
