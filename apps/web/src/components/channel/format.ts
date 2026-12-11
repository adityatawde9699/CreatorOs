import type { ChannelMetric } from "@/lib/api/types";
import { formatClock, formatInt } from "@/lib/format";

/** A metric value in its unit: counts as integers, hours to one decimal, durations as m:ss. */
export function formatMetric(value: number | null | undefined, unit: ChannelMetric["unit"]): string {
  if (value === null || value === undefined) return "—";
  if (unit === "count") return formatInt(Math.round(value));
  if (unit === "hours") return value.toLocaleString(undefined, { maximumFractionDigits: 1 });
  if (unit === "seconds") return formatClock(value);
  return `${value.toLocaleString(undefined, { maximumFractionDigits: 2 })}%`;
}

export function formatPeriod(start: string, end: string): string {
  const f = (d: string) => new Date(`${d}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  return start === end ? f(start) : `${f(start)} – ${f(end)}`;
}
