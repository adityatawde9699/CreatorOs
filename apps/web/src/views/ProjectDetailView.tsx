"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { ConsistencyCard } from "@/components/content/ConsistencyCard";
import { ContentViewer } from "@/components/content/ContentViewer";
import { ExportButtons } from "@/components/content/ExportButtons";
import { PlanCard } from "@/components/content/PlanCard";
import { VerificationReport } from "@/components/content/VerificationReport";
import { Empty, Notice, PageHeader, Progress, StatusBadge } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ContentSummary, ProjectClaimOut, ProjectDetail } from "@/lib/api/content-types";
import { AUDIENCE_LABEL, isRunning } from "@/lib/content";
import { formatDate, formatInt } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";
import { must, useLoad } from "@/lib/useLoad";

export function ProjectDetailView() {
  const { id } = useParams<{ id: string }>();
  const project = useLoad(
    async () =>
      must(await api.GET("/projects/{project_id}", { params: { path: { project_id: id } } }), "project"),
    `project-${id}`,
  );
  const claims = useLoad(
    async () =>
      must(
        await api.GET("/projects/{project_id}/claims", { params: { path: { project_id: id } } }),
        "claims",
      ),
    `project-claims-${id}`,
  );
  const reloadProject = project.reload;
  const reloadClaims = claims.reload;
  const reload = async () => {
    await Promise.all([reloadProject(), reloadClaims()]);
  };
  const p = project.data;

  // Refresh when the newest plan or draft finishes.
  const plan = p?.plans[0];
  const running = p?.contents.find((c) => isRunning(c.status));
  const planJob = useJobStream(plan && isRunning(plan.status) ? plan.job_id : null);
  const draftJob = useJobStream(running?.job_id);
  const planDone = planJob !== null && TERMINAL.has(planJob.status);
  const draftDone = draftJob !== null && TERMINAL.has(draftJob.status);
  useEffect(() => {
    if (planDone || draftDone) void reloadProject();
  }, [planDone, draftDone, reloadProject]);

  if (project.error) return <Notice tone="error">{project.error}</Notice>;
  if (!p) return <p className="muted">Loading project…</p>;

  return (
    <div className="stack">
      <div className="subtle">
        <Link href="/projects">Projects</Link> / {p.title}
      </div>
      <PageHeader
        title={p.title}
        description={`${AUDIENCE_LABEL[p.audience] ?? p.audience} · ${p.tone} tone · ${p.complexity} · English`}
      />
      {p.brief ? <p style={{ margin: 0 }}>{p.brief}</p> : null}
      {!p.model ? (
        <Notice tone="info">
          Planning and writing need AI enabled and a language model (Settings → AI providers). You can still add
          sources and write a plan by hand.
        </Notice>
      ) : null}
      <SourcesCard project={p} onChanged={reload} />
      <ClaimsCard claims={claims.data ?? []} error={claims.error} />
      <PlanCard project={p} claims={claims.data ?? []} onChanged={reload} />
      <DraftsCard project={p} claims={claims.data ?? []} onChanged={reloadProject} runningProgress={draftJob?.progress ?? 0} />
      <ConsistencyCard project={p} />
    </div>
  );
}

function SourcesCard({ project, onChanged }: { project: ProjectDetail; onChanged: () => Promise<void> }) {
  const { canWrite } = useAuth();
  const sources = useLoad(async () => must(await api.GET("/sources"), "sources"), "project-source-options");
  const [chosen, setChosen] = useState("");
  const [error, setError] = useState<string | null>(null);
  const inProject = new Set(project.sources.map((s) => s.document_id));
  const options = (sources.data ?? []).filter((s) => s.status === "ready" && !inProject.has(s.id));

  async function add() {
    setError(null);
    const { data, error: err } = await api.POST("/projects/{project_id}/sources", {
      params: { path: { project_id: project.id } },
      body: { document_id: chosen },
    });
    if (!data) setError(errorMessage(err, "Could not add the source."));
    setChosen("");
    await onChanged();
  }

  async function remove(documentId: string) {
    setError(null);
    const { data, error: err } = await api.DELETE("/projects/{project_id}/sources/{document_id}", {
      params: { path: { project_id: project.id, document_id: documentId } },
    });
    if (!data) setError(errorMessage(err, "Could not remove the source."));
    await onChanged();
  }

  return (
    <section className="card stack" aria-labelledby="sources-heading">
      <h2 id="sources-heading" style={{ fontSize: "1.05rem", margin: 0 }}>
        Sources
      </h2>
      {error ? <Notice tone="error">{error}</Notice> : null}
      {project.sources.length === 0 ? (
        <Empty>No sources yet. Add a source whose claims you have extracted.</Empty>
      ) : (
        <ul className="plain-list">
          {project.sources.map((s) => (
            <li key={s.document_id} className="row" style={{ justifyContent: "space-between" }}>
              <Link href={`/sources/${s.document_id}`}>{s.title}</Link>
              {canWrite ? (
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => void remove(s.document_id)}>
                  Remove
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {canWrite && options.length ? (
        <div className="row">
          <label className="visually-hidden" htmlFor="add-source">
            Source to add
          </label>
          <select id="add-source" value={chosen} onChange={(e) => setChosen(e.target.value)}>
            <option value="">Choose a source…</option>
            {options.map((s) => (
              <option key={s.id} value={s.id}>
                {s.title}
              </option>
            ))}
          </select>
          <button type="button" className="btn" disabled={!chosen} onClick={() => void add()}>
            Add source
          </button>
        </div>
      ) : null}
    </section>
  );
}

function ClaimsCard({ claims, error }: { claims: ProjectClaimOut[]; error: string | null }) {
  return (
    <section className="card stack" aria-labelledby="project-claims-heading">
      <details>
        <summary>
          <h2 id="project-claims-heading" style={{ fontSize: "1.05rem", margin: 0, display: "inline" }}>
            Claims ({formatInt(claims.length)})
          </h2>{" "}
          <span className="subtle">numbered once; every format cites the same numbers</span>
        </summary>
        {error ? <Notice tone="error">{error}</Notice> : null}
        <ol className="project-claims">
          {claims.map((c) => (
            <li key={c.number}>
              <strong>C{c.number}</strong> {c.statement}{" "}
              <span className="subtle">
                ({c.document_title}
                {c.page ? `, p. ${c.page}` : ""})
              </span>
            </li>
          ))}
        </ol>
      </details>
    </section>
  );
}

function DraftsCard({
  project,
  claims,
  onChanged,
  runningProgress,
}: {
  project: ProjectDetail;
  claims: ProjectClaimOut[];
  onChanged: () => Promise<void>;
  runningProgress: number;
}) {
  const { canWrite } = useAuth();
  const plan = project.plans.find((p) => p.status === "ready");
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const current = selected ?? project.contents.find((c) => c.status === "ready")?.id ?? null;
  const item = useLoad(
    async () =>
      current
        ? must(
            await api.GET("/projects/{project_id}/contents/{content_id}", {
              params: { path: { project_id: project.id, content_id: current } },
            }),
            "draft",
          )
        : null,
    `content-${current ?? "none"}-${project.contents.find((c) => c.id === current)?.status ?? ""}`,
  );

  async function write(format: string) {
    if (!plan) return;
    setBusy(true);
    setError(null);
    const { data, error: err } = await api.POST("/projects/{project_id}/contents", {
      params: { path: { project_id: project.id } },
      body: { plan_id: plan.id, format: format as "article" },
    });
    setBusy(false);
    if (!data) setError(errorMessage(err, "Could not start writing."));
    else setSelected(data.id);
    await onChanged();
  }

  return (
    <section className="card stack" aria-labelledby="drafts-heading">
      <h2 id="drafts-heading" style={{ fontSize: "1.05rem", margin: 0 }}>
        Drafts
      </h2>
      {!plan ? (
        <Empty>Make a plan first; every format is written from the same plan and claims.</Empty>
      ) : canWrite && project.model ? (
        <div className="stack" style={{ gap: 6 }}>
          <div className="row" role="group" aria-label="Write a format">
            {project.formats.map((f) => (
              <button key={f.id} type="button" className="btn btn-sm" disabled={busy} onClick={() => void write(f.id)}>
                {f.name}
              </button>
            ))}
          </div>
          <span className="subtle">
            Writes from plan version {plan.version}. Sends the planned claims to {project.model.provider_name} (
            {project.model.model}), billed by them.
          </span>
        </div>
      ) : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      {project.contents.length ? (
        <ul className="plain-list" aria-label="Drafts">
          {project.contents.map((c) => (
            <DraftRow key={c.id} c={c} active={c.id === current} onSelect={() => setSelected(c.id)} progress={runningProgress} />
          ))}
        </ul>
      ) : null}
      {item.error ? <Notice tone="error">{item.error}</Notice> : null}
      {item.data && item.data.status === "ready" ? (
        <>
          <ContentViewer item={item.data} claims={claims} />
          <ExportButtons projectId={project.id} item={item.data} />
          <VerificationReport
            key={item.data.id}
            projectId={project.id}
            item={item.data}
            onApplied={async (id) => {
              setSelected(id);
              await onChanged();
            }}
          />
        </>
      ) : null}
    </section>
  );
}

function DraftRow({
  c,
  active,
  onSelect,
  progress,
}: {
  c: ContentSummary;
  active: boolean;
  onSelect: () => void;
  progress: number;
}) {
  return (
    <li className="row" style={{ justifyContent: "space-between" }}>
      <button type="button" className="btn btn-ghost btn-sm" aria-pressed={active} onClick={onSelect} disabled={c.status !== "ready"}>
        {c.format_name} v{c.version}
      </button>
      <span className="row subtle" style={{ gap: 8 }}>
        {isRunning(c.status) ? (
          <Progress value={progress} label={`${c.format_name} progress`} />
        ) : (
          <StatusBadge status={c.status === "ready" ? "ready" : c.status} />
        )}
        {c.status === "failed" && c.error ? <span className="text-danger">{c.error}</span> : null}
        {c.status === "ready" ? (
          <span>
            {formatInt(c.word_count ?? 0)} words · {formatInt(c.citation_count)} cited ·{" "}
            {c.problem_count ? `${formatInt(c.problem_count)} problems` : "checks passed"}
          </span>
        ) : null}
        <span>plan v{c.plan_version}</span>
        <span>{formatDate(c.created_at)}</span>
      </span>
    </li>
  );
}
