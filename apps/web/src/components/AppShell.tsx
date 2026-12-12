"use client";

import {
  Building2,
  CalendarCheck,
  ChevronDown,
  ChevronRight,
  Clapperboard,
  FileStack,
  FolderKanban,
  Gauge,
  KeyRound,
  ListChecks,
  LogOut,
  type LucideIcon,
  Quote,
  UserRound,
  Youtube,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { api, errorMessage } from "@/lib/api/client";
import type { MeResponse } from "@/lib/api/types";
import { API_URL, type Session, getSession, refreshSession, setSession, signOut, subscribe } from "@/lib/session";

import { type Auth, AuthContext } from "./AuthContext";
import { BrandMark } from "./BrandMark";
import { CrumbProvider, useCrumbTitle } from "./Breadcrumb";
import { ThemeToggle } from "./ThemeToggle";
import { Notice } from "./ui";

/** True on phone widths, where the account controls move from the rail to the page foot. Rendered
 * in one place only, so each control exists once. */
function useNarrow(): boolean {
  const [narrow, setNarrow] = useState(false);
  useEffect(() => {
    const media = window.matchMedia("(max-width: 860px)");
    const update = () => setNarrow(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  return narrow;
}

type NavLink = { href: string; label: string; icon: LucideIcon };

// Only pages that exist. Unbuilt features (thumbnails, publishing, growth insights) stay out.
const NAV: { heading: string; links: NavLink[] }[] = [
  {
    heading: "Workspace",
    links: [
      { href: "/profile", label: "Profile", icon: UserRound },
      { href: "/channel", label: "Channel", icon: Youtube },
      { href: "/projects", label: "Projects", icon: FolderKanban },
      { href: "/sources", label: "Sources", icon: Quote },
      { href: "/media", label: "Media", icon: Clapperboard },
      { href: "/publishing", label: "Publishing", icon: CalendarCheck },
    ],
  },
  {
    heading: "Manage",
    links: [
      { href: "/files", label: "Files", icon: FileStack },
      { href: "/jobs", label: "Jobs", icon: ListChecks },
      { href: "/settings/providers", label: "AI providers", icon: KeyRound },
      { href: "/settings/usage", label: "Usage", icon: Gauge },
      { href: "/settings/workspace", label: "Workspace", icon: Building2 },
    ],
  },
];
const ALL_LINKS = NAV.flatMap((g) => g.links);

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? "")).toUpperCase() || "?";
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [session, setLocal] = useState<Session | null>(getSession());
  const [me, setMe] = useState<MeResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Signed out, here or elsewhere (logout, or the refresh token was revoked): forget the
  // account and leave the app.
  useEffect(
    () =>
      subscribe((s) => {
        setLocal(s);
        if (s) return;
        setMe(null);
        router.replace("/login");
      }),
    [router],
  );
  const narrow = useNarrow();

  const loadMe = useCallback(async () => {
    const { data, error: err } = await api.GET("/me");
    if (data) {
      setMe(data);
      setError(null);
    } else setError(errorMessage(err, "Could not load your account."));
  }, []);

  useEffect(() => {
    let active = true;
    (async () => {
      let s: Session | null;
      try {
        s = getSession() ?? (await refreshSession());
      } catch (err) {
        // fetch rejects only when no response arrived: the API is down or unreachable.
        if (!active) return;
        if (!(err instanceof TypeError)) throw err;
        setError(`Cannot reach the CreatorOS API at ${API_URL}. Check that it is running.`);
        return;
      }
      if (!active) return;
      // Next keeps this shell alive while hidden, where it hears nothing: after signing out and
      // in again it comes back with the old state, so take the session as it is now.
      setLocal(s);
      if (!s) {
        setMe(null);
        router.replace("/login");
        return;
      }
      await loadMe();
    })();
    return () => {
      active = false;
    };
  }, [router, loadMe]);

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

  async function onSignOut() {
    await signOut();
    router.replace("/login");
  }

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
      <CrumbProvider>
        <a className="skip-link" href="#main">
          Skip to content
        </a>
        <div className="shell">
          <aside className="sidebar">
            <div className="brand">
              <BrandMark />
              CreatorOS
            </div>
            <div>
              <label className="ws-switch">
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
                <ChevronDown size={16} strokeWidth={1.75} aria-hidden />
              </label>
              <span className="ws-role">Your role: {auth.role}</span>
            </div>
            <Suspense fallback={<MainNav pathname={null} />}>
              <CurrentNav />
            </Suspense>
            {narrow ? null : (
              <div className="sidebar-footer">
                <Account auth={auth} onSignOut={onSignOut} />
              </div>
            )}
          </aside>
          <main id="main" className="main" tabIndex={-1}>
            <Suspense fallback={<TopBar pathname={null} />}>
              <CurrentTopBar />
            </Suspense>
            {/* Remount all pages on workspace switch so no data from the old one lingers. */}
            <div className="main-inner" key={auth.workspace.id}>
              {children}
            </div>
            {narrow ? (
              <footer className="mobile-account" aria-label="Account">
                <Account auth={auth} onSignOut={onSignOut} />
              </footer>
            ) : null}
          </main>
        </div>
      </CrumbProvider>
    </AuthContext.Provider>
  );
}

function Account({ auth, onSignOut }: { auth: Auth; onSignOut: () => Promise<void> }) {
  return (
    <>
      <div className="who">
        <span className="avatar" aria-hidden>
          {initials(auth.me.user.display_name)}
        </span>
        <span className="who-text">
          <span>{auth.me.user.display_name}</span>
          <span className="subtle" title={auth.me.user.email}>
            {auth.me.user.email}
          </span>
        </span>
      </div>
      <div className="sidebar-tools">
        <ThemeToggle />
        <button type="button" className="btn btn-sm btn-ghost" onClick={() => void onSignOut()}>
          <LogOut size={14} strokeWidth={1.75} aria-hidden />
          Sign out
        </button>
      </div>
    </>
  );
}

function CurrentTopBar() {
  return <TopBar pathname={usePathname()} />;
}

/** Section, then the page's own title when it is a page inside that section. */
function TopBar({ pathname }: { pathname: string | null }) {
  const title = useCrumbTitle();
  const section = pathname ? ALL_LINKS.find((l) => pathname.startsWith(l.href)) : undefined;
  const nested = section && pathname !== section.href;
  return (
    <nav className="topbar" aria-label="Breadcrumb">
      {section ? (
        nested ? (
          <>
            <Link href={section.href}>{section.label}</Link>
            <ChevronRight size={14} strokeWidth={1.75} aria-hidden />
            <span aria-current="page">{title ?? "…"}</span>
          </>
        ) : (
          <span aria-current="page">{section.label}</span>
        )
      ) : (
        <span aria-current="page">{title ?? ""}</span>
      )}
    </nav>
  );
}

/** The path is request data on dynamic routes, so the marker for the current page streams in. */
function CurrentNav() {
  return <MainNav pathname={usePathname()} />;
}

function MainNav({ pathname }: { pathname: string | null }) {
  const ref = useRef<HTMLElement>(null);
  // On narrow screens the nav is one scrolling row: keep the current page in view.
  useEffect(() => {
    ref.current?.querySelector('[aria-current="page"]')?.scrollIntoView({ block: "nearest", inline: "center" });
  }, [pathname]);
  return (
    <nav ref={ref} aria-label="Main" className="stack" style={{ gap: 0 }}>
      {NAV.map((group) => (
        <div key={group.heading} className="nav-group">
          <div className="nav-heading">{group.heading}</div>
          {group.links.map(({ href, label, icon: Icon }) => (
            <Link
              key={href}
              href={href}
              className="nav-link"
              aria-current={pathname?.startsWith(href) ? "page" : undefined}
            >
              <Icon size={16} strokeWidth={1.75} aria-hidden />
              {label}
            </Link>
          ))}
        </div>
      ))}
    </nav>
  );
}
