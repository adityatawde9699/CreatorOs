import type { ChannelMetric, ChannelOverview, ChannelSpread } from "@/lib/api/types";

import { formatMetric, formatPeriod } from "./format";

function SpreadCells({ s, unit, minN }: { s: ChannelSpread; unit: ChannelMetric["unit"]; minN: number }) {
  if (!s.enough)
    return (
      <td colSpan={2} className="subtle">
        Not enough data: {s.n} video{s.n === 1 ? "" : "s"}, needs {minN}
      </td>
    );
  return (
    <>
      <td className="num">{formatMetric(s.median, unit)}</td>
      <td className="num">
        {formatMetric(s.p25, unit)} – {formatMetric(s.p75, unit)}
      </td>
    </>
  );
}

/** Medians and interquartile ranges per metric, each with its sample size and source. */
export function ChannelSummary({ data }: { data: ChannelOverview }) {
  const metric = Object.fromEntries(data.metrics.map((m) => [m.key, m]));
  if (!data.totals.length && !data.ages.length) return null;
  return (
    <section className="card stack">
      <div>
        <h2>Typical video</h2>
        <p className="muted">
          Median per video, with the middle half of videos (25th–75th percentile). Computed from YouTube’s daily numbers and your imported files; below {data.min_n} videos no
          summary is shown.
        </p>
      </div>
      {data.totals.length ? (
        <div className="table-wrap">
          <table>
            <caption className="subtle">Totals for a period (videos of different ages, so newer videos have had less time)</caption>
            <thead>
              <tr>
                <th scope="col">Metric</th>
                <th scope="col">Period</th>
                <th scope="col" className="num">Videos (n)</th>
                <th scope="col" className="num">Median</th>
                <th scope="col" className="num">Middle half</th>
                <th scope="col">Source</th>
              </tr>
            </thead>
            <tbody>
              {data.totals.map((g) => (
                <tr key={`${g.metric}-${g.period_start}-${g.period_end}-${g.source}`}>
                  <th scope="row">{metric[g.metric]?.label ?? g.metric}</th>
                  <td>{formatPeriod(g.period_start, g.period_end)}</td>
                  <td className="num">{g.spread.n}</td>
                  <SpreadCells s={g.spread} unit={metric[g.metric]?.unit ?? "count"} minN={data.min_n} />
                  <td>{g.source === "api" ? "YouTube API" : "Imported by you"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {data.ages.length ? (
        <div className="table-wrap">
          <table>
            <caption className="subtle">At the same age: the first 7 or 28 days after publishing, only for videos with every one of those days in daily data</caption>
            <thead>
              <tr>
                <th scope="col">Metric</th>
                <th scope="col">First</th>
                <th scope="col" className="num">Videos (n)</th>
                <th scope="col" className="num">Median</th>
                <th scope="col" className="num">Middle half</th>
              </tr>
            </thead>
            <tbody>
              {data.ages.map((g) => (
                <tr key={`${g.metric}-${g.age_days}`}>
                  <th scope="row">{metric[g.metric]?.label ?? g.metric}</th>
                  <td>{g.age_days} days</td>
                  <td className="num" title={`${g.videos_with_daily} videos have some daily data`}>
                    {g.spread.n} of {g.videos_with_daily}
                  </td>
                  <SpreadCells s={g.spread} unit={metric[g.metric]?.unit ?? "count"} minN={data.min_n} />
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  );
}
