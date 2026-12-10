"use client";

import { Empty, Notice } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { ConsistencyGroup, ProjectDetail } from "@/lib/api/content-types";
import { formatInt } from "@/lib/format";
import { must, useLoad } from "@/lib/useLoad";

/** Values the project's drafts state differently for the same source claim (computed in code). */
export function ConsistencyCard({ project }: { project: ProjectDetail }) {
  const ready = project.contents.filter((c) => c.status === "ready");
  const report = useLoad(
    async () =>
      must(
        await api.GET("/projects/{project_id}/consistency", {
          params: { path: { project_id: project.id } },
        }),
        "consistency",
      ),
    `consistency-${project.id}-${ready.map((c) => c.id).join(",")}`,
  );
  if (ready.length < 2) return null;
  const data = report.data;
  const conflicts = data?.groups.filter((g) => g.status === "conflict").length ?? 0;
  return (
    <section className="card stack" aria-labelledby="consistency-heading">
      <h2 id="consistency-heading" className="card-title">
        Consistency across drafts
      </h2>
      {report.error ? <Notice tone="error">{report.error}</Notice> : null}
      {data ? (
        <>
          <span className="subtle">
            Compares the numbers and years that the latest version of each format (
            {data.drafts.map((d) => `${d.format_name} v${d.version}`).join(", ")}) writes next to the same cited claim.
            Checked in code, no AI.
          </span>
          {data.groups.length === 0 ? (
            <Empty>The drafts agree on every value they cite.</Empty>
          ) : (
            <>
              {conflicts ? (
                <Notice tone="warn">
                  {formatInt(conflicts)} {conflicts === 1 ? "claim is" : "claims are"} stated with a value that
                  isn&apos;t in the source.
                </Notice>
              ) : null}
              <ul className="plain-list" aria-label="Differences between drafts">
                {data.groups.map((g) => (
                  <Group key={`${g.claim_number}-${g.kind}`} g={g} />
                ))}
              </ul>
            </>
          )}
        </>
      ) : null}
    </section>
  );
}

function Group({ g }: { g: ConsistencyGroup }) {
  return (
    <li className="stack" style={{ gap: 4 }}>
      <div>
        <span className={g.status === "conflict" ? "badge badge-danger" : "badge"}>
          {g.status === "conflict" ? "Conflict" : "Differs"}
        </span>{" "}
        <strong>C{g.claim_number}</strong> {g.statement}
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">Draft</th>
              <th scope="col">Value ({g.kind})</th>
              <th scope="col">Sentence</th>
            </tr>
          </thead>
          <tbody>
            {g.drafts.map((d) => (
              <tr key={d.content_id}>
                <td>
                  {d.format_name} v{d.version}
                </td>
                <td>
                  {d.values.map((v, i) => (
                    <span key={i}>
                      {i ? ", " : ""}
                      {v.text}
                      {v.in_source ? "" : " (not in source)"}
                    </span>
                  ))}
                </td>
                <td className="subtle">{d.sentence}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </li>
  );
}
