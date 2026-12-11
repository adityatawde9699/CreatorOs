"use client";

import { useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { MembersCard } from "@/components/MembersCard";
import { Notice, PageHeader } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";

export function WorkspaceView() {
  const { workspace, isOwner, reloadMe, switchWorkspace, role } = useAuth();
  const [name, setName] = useState(workspace.name);
  const [renameMsg, setRenameMsg] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [createError, setCreateError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function rename(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    const { data, error } = await api.PATCH("/workspaces/{workspace_id}", {
      params: { path: { workspace_id: workspace.id } },
      body: { name },
    });
    setBusy(false);
    if (!data) {
      setRenameMsg({ tone: "error", text: errorMessage(error, "Could not rename.") });
      return;
    }
    setRenameMsg({ tone: "ok", text: "Workspace renamed." });
    await reloadMe();
  }

  async function create(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const newName = String(new FormData(form).get("new_name"));
    setBusy(true);
    setCreateError(null);
    const { data, error } = await api.POST("/workspaces", { body: { name: newName } });
    if (!data) {
      setBusy(false);
      setCreateError(errorMessage(error, "Could not create the workspace."));
      return;
    }
    try {
      await switchWorkspace(data.id);
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : "Created, but could not switch to it.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack">
      <PageHeader title="Workspace" description={`You are ${role === "owner" ? "an owner" : `an ${role}`} of this workspace.`} />
      <section className="card" aria-labelledby="name-heading">
        <div className="card-header">
          <h2 id="name-heading">Name</h2>
        </div>
        <form className="row" method="post" style={{ alignItems: "flex-end" }} onSubmit={rename}>
          <div className="field" style={{ flex: 1, maxWidth: 360 }}>
            <label htmlFor="ws-name">Workspace name</label>
            <input
              id="ws-name"
              type="text"
              value={name}
              required
              maxLength={120}
              disabled={!isOwner}
              onChange={(e) => setName(e.target.value)}
            />
          </div>
          {isOwner ? (
            <button type="submit" className="btn" disabled={busy || !name.trim() || name === workspace.name}>
              Rename
            </button>
          ) : null}
        </form>
        {renameMsg ? (
          <div style={{ marginTop: 12 }}>
            <Notice tone={renameMsg.tone}>{renameMsg.text}</Notice>
          </div>
        ) : null}
      </section>
      <MembersCard />
      <section className="card" aria-labelledby="new-heading">
        <div className="card-header">
          <h2 id="new-heading">New workspace</h2>
        </div>
        <p className="muted" style={{ marginBottom: 12 }}>
          Workspaces keep files, providers, budgets and usage completely separate, for example one per
          channel or client.
        </p>
        <form className="row" method="post" style={{ alignItems: "flex-end" }} onSubmit={create}>
          <div className="field" style={{ flex: 1, maxWidth: 360 }}>
            <label htmlFor="new_name">Name</label>
            <input id="new_name" name="new_name" type="text" required maxLength={120} />
          </div>
          <button type="submit" className="btn btn-primary" disabled={busy}>
            Create and switch
          </button>
        </form>
        {createError ? (
          <div style={{ marginTop: 12 }}>
            <Notice tone="error">{createError}</Notice>
          </div>
        ) : null}
      </section>
    </div>
  );
}
