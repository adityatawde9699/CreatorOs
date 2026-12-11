"use client";

import { useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { Notice } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import { must, useLoad } from "@/lib/useLoad";

const ROLES = ["owner", "editor", "viewer"] as const;
type Role = (typeof ROLES)[number];

/** Who is in the workspace. Owners add people who already have an account, by email. */
export function MembersCard() {
  const { workspace, isOwner } = useAuth();
  const path = { workspace_id: workspace.id };
  const members = useLoad(
    async () => must(await api.GET("/workspaces/{workspace_id}/members", { params: { path } }), "members"),
    `members-${workspace.id}`,
  );
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function add(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    setBusy(true);
    setError(null);
    const { data: added, error: err } = await api.POST("/workspaces/{workspace_id}/members", {
      params: { path },
      body: { email: String(data.get("email")), role: String(data.get("role")) as "editor" | "viewer" },
    });
    setBusy(false);
    if (!added) setError(errorMessage(err, "Could not add them."));
    else form.reset();
    await members.reload();
  }

  async function change(userId: string, role: Role | null) {
    setError(null);
    const params = { path: { ...path, user_id: userId } };
    const { error: err, response } =
      role === null
        ? await api.DELETE("/workspaces/{workspace_id}/members/{user_id}", { params })
        : await api.PATCH("/workspaces/{workspace_id}/members/{user_id}", { params, body: { role } });
    if (!response.ok) setError(errorMessage(err, "Could not change the member."));
    await members.reload();
  }

  return (
    <section className="card stack" aria-labelledby="members-heading">
      <div className="card-header">
        <h2 id="members-heading">Members</h2>
      </div>
      {members.error ? <Notice tone="error">{members.error}</Notice> : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Email</th>
              <th scope="col">Role</th>
              {isOwner ? <th scope="col">Remove</th> : null}
            </tr>
          </thead>
          <tbody>
            {(members.data ?? []).map((m) => (
              <tr key={m.user_id}>
                <td>{m.display_name}</td>
                <td>{m.email}</td>
                <td>
                  {isOwner ? (
                    <select
                      aria-label={`Role of ${m.email}`}
                      value={m.role}
                      onChange={(e) => void change(m.user_id, e.target.value as Role)}
                    >
                      {ROLES.map((r) => (
                        <option key={r} value={r}>
                          {r}
                        </option>
                      ))}
                    </select>
                  ) : (
                    m.role
                  )}
                </td>
                {isOwner ? (
                  <td>
                    <button type="button" className="btn btn-sm" onClick={() => void change(m.user_id, null)}>
                      Remove
                    </button>
                  </td>
                ) : null}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {isOwner ? (
        <form className="row" method="post" style={{ alignItems: "flex-end" }} onSubmit={add}>
          <div className="field" style={{ flex: 1, maxWidth: 360 }}>
            <label htmlFor="member-email">Email of an existing account</label>
            <input id="member-email" name="email" type="email" required maxLength={320} />
          </div>
          <div className="field">
            <label htmlFor="member-role">Role</label>
            <select id="member-role" name="role" defaultValue="editor">
              <option value="editor">editor</option>
              <option value="viewer">viewer</option>
            </select>
          </div>
          <button type="submit" className="btn" disabled={busy}>
            Add
          </button>
        </form>
      ) : null}
      {isOwner ? (
        <span className="subtle">
          They sign up first; nothing is sent to them. Editors can write and review, viewers can only read. Removal
          takes effect on their next action.
        </span>
      ) : null}
    </section>
  );
}
