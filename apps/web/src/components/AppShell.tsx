"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";

import { api, errorMessage } from "@/lib/api/client";
import type { MeResponse } from "@/lib/api/types";
import { type Session, getSession, refreshSession, setSession, signOut, subscribe } from "@/lib/session";

import { type Auth, AuthContext } from "./AuthContext";
import { ThemeToggle } from "./ThemeToggle";
import { Notice } from "./ui";

const NAV = [
  {
    heading: "Workspace",
    links: [
      { href: "/profile", label: "Profile" },
      { href: "/channel", label: "Channel" },
      { href: "/projects", label: "Projects" },
      { href: "/sources", label: "Sources" },
      { href: "/media", label: "Media" },
      { href: "/files", label: "Files" },
      { href: "/jobs", label: "Jobs" },
    ],
  },
  {
    heading: "Settings",
    links: [
      { href: "/settings/providers", label: "AI providers" },
      { href: "/settings/usage", label: "Usage" },
      { href: "/settings/workspace", label: "Workspace" },
    ],
  },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [session, setLocal] = useState<Session | null>(getSession());
  const [me, setMe] = useState<MeResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => subscribe(setLocal), []);

  const loadMe = useCallback(async () => {
    const { data, error: err } = await api.GET("/me");
    if (data) setMe(data);
    else setError(errorMessage(err, "Could not load your account."));
  }, []);

  useEffect(() => {
    let active = true;
    (async () => {
      const s = getSession() ?? (await refreshSession());
      if (!active) return;
      if (!s) {
        router.replace("/login");
        return;
      }
      await loadMe();
    })();
    return () => {
      active = false;
    };
  }, [router, loadMe]);

  // Signed out elsewhere (logout, or the refresh token was revoked): leave the app.
  useEffect(() => {
    if (me && !session) router.replace("/login");
  }, [me, session, router]);

  const switchWorkspace = useCallback(
    async (id: string) => {
      const { data, error: err } = await api.POST("/auth/switch-workspace", {
        body: { workspace_id: id },
      });
      if (!data) throw new Error(errorMessage(err, "Could not switch workspace."));
      setSession(data);
      await loadMe();
    },
    [loadMe],
  );

  const auth = useMemo<Auth | null>(() => {
    if (!me || !session) return null;
    const workspace = me.workspaces.find((w) => w.id === session.workspaceId);
    if (!workspace) return null;
    return {
      me,
      workspace,
      role: session.role,
      canWrite: session.role === "owner" || session.role === "editor",
      isOwner: session.role === "owner",
      reloadMe: loadMe,
      switchWorkspace,
    };
  }, [me, session, loadMe, switchWorkspace]);

  if (error) {
    return (
      <main className="auth">
        <Notice tone="error">{error}</Notice>
      </main>
    );
  }
  if (!auth) {
    return (
      <main className="auth" aria-busy="true">
        <p className="muted">Loading…</p>
      </main>
    );
  }

  return (
    <AuthContext.Provider value={auth}>
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <div className="shell">
        <aside className="sidebar">
          <div className="brand">CreatorOS</div>
          <label className="field" style={{ padding: "0 8px" }}>
            <span className="visually-hidden">Current workspace</span>
            <select
              value={auth.workspace.id}
              onChange={(e) => {
                switchWorkspace(e.target.value).catch((err: Error) => setError(err.message));
              }}
            >
              {auth.me.workspaces.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name}
                </option>
              ))}
            </select>
            <span className="subtle">Your role: {auth.role}</span>
          </label>
          <Suspense fallback={<MainNav pathname={null} />}>
            <CurrentNav />
          </Suspense>
          <div className="sidebar-footer">
            <div>
              <div>{auth.me.user.display_name}</div>
              <div className="subtle" style={{ overflowWrap: "anywhere" }}>
                {auth.me.user.email}
              </div>
            </div>
            <ThemeToggle />
            <button
              type="button"
              className="btn btn-sm"
              onClick={async () => {
                await signOut();
                router.replace("/login");
              }}
            >
              Sign out
            </button>
          </div>
        </aside>
        <main id="main" className="main" tabIndex={-1}>
          {/* Remount all pages on workspace switch so no data from the old one lingers. */}
          <div key={auth.workspace.id}>{children}</div>
        </main>
      </div>
    </AuthContext.Provider>
  );
}

/** The path is request data on dynamic routes, so the marker for the current page streams in. */
function CurrentNav() {
  return <MainNav pathname={usePathname()} />;
}

function MainNav({ pathname }: { pathname: string | null }) {
  return (
    <nav aria-label="Main" className="stack" style={{ gap: 18 }}>
      {NAV.map((group) => (
        <div key={group.heading} className="nav-group">
          <div className="nav-heading">{group.heading}</div>
          {group.links.map((link) => (
            <Link
              key={link.href}
              href={link.href}
              className="nav-link"
              aria-current={pathname?.startsWith(link.href) ? "page" : undefined}
            >
              {link.label}
            </Link>
          ))}
        </div>
      ))}
    </nav>
  );
}
