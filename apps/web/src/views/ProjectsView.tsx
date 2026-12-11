"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { Empty, Notice, PageHeader } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import { AUDIENCE_LABEL, AUDIENCES, COMPLEXITIES, TONES } from "@/lib/content";
import { formatDate } from "@/lib/format";
import { must, useLoad } from "@/lib/useLoad";

export function ProjectsView() {
  const { canWrite } = useAuth();
  const projects = useLoad(async () => must(await api.GET("/projects"), "projects"), "projects");

  return (
    <div className="stack">
      <PageHeader
        title="Projects"
        description="Turn the claims in your sources into articles, scripts and posts. Every fact cites the claim it comes from."
      />
      {canWrite ? <NewProject /> : null}
      {projects.error ? <Notice tone="error">{projects.error}</Notice> : null}
      <div className="card">
        {projects.loading ? (
          <p className="muted">Loading projects…</p>
        ) : !projects.data?.length ? (
          <Empty>No projects yet.</Empty>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">Project</th>
                  <th scope="col">Audience</th>
                  <th scope="col">Updated</th>
                </tr>
              </thead>
              <tbody>
                {projects.data.map((p) => (
                  <tr key={p.id}>
                    <td>
                      <Link href={`/projects/${p.id}`}>{p.title}</Link>
                    </td>
                    <td>{AUDIENCE_LABEL[p.audience] ?? p.audience}</td>
                    <td>{formatDate(p.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

function NewProject() {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    const { data, error: err } = await api.POST("/projects", {
      body: {
        title: String(form.get("title")),
        brief: String(form.get("brief") ?? ""),
        audience: form.get("audience") as (typeof AUDIENCES)[number],
        tone: form.get("tone") as (typeof TONES)[number],
        complexity: form.get("complexity") as (typeof COMPLEXITIES)[number],
      },
    });
    setBusy(false);
    if (!data) {
      setError(errorMessage(err, "Could not create the project."));
      return;
    }
    router.push(`/projects/${data.id}`);
  }

  return (
    <form className="card form" method="post" onSubmit={onSubmit} aria-labelledby="new-project">
      <h2 id="new-project" style={{ fontSize: "1.05rem", margin: 0 }}>
        New project
      </h2>
      {error ? <Notice tone="error">{error}</Notice> : null}
      <div className="field">
        <label htmlFor="title">Title</label>
        <input id="title" name="title" required maxLength={200} />
      </div>
      <div className="field">
        <label htmlFor="brief">Brief</label>
        <textarea id="brief" name="brief" rows={3} maxLength={4000} placeholder="What should the content achieve, and for whom?" />
      </div>
      <div className="form-grid">
        <Choice name="audience" label="Audience" values={AUDIENCES} labels={AUDIENCE_LABEL} />
        <Choice name="tone" label="Tone" values={TONES} />
        <Choice name="complexity" label="Complexity" values={COMPLEXITIES} initial="moderate" />
      </div>
      <div>
        <button type="submit" className="btn btn-primary" disabled={busy}>
          Create project
        </button>
      </div>
    </form>
  );
}

export function Choice({
  name,
  label,
  values,
  labels,
  initial,
}: {
  name: string;
  label: string;
  values: readonly string[];
  labels?: Record<string, string>;
  initial?: string;
}) {
  return (
    <div className="field">
      <label htmlFor={name}>{label}</label>
      <select id={name} name={name} defaultValue={initial ?? values[0]}>
        {values.map((v) => (
          <option key={v} value={v}>
            {labels?.[v] ?? v.charAt(0).toUpperCase() + v.slice(1)}
          </option>
        ))}
      </select>
    </div>
  );
}
