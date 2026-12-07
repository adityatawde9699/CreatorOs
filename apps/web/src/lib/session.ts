/**
 * Session state for the browser.
 *
 * The access token lives only in memory. The refresh token is an httpOnly cookie that the
 * API rotates on every use and treats a replayed (already rotated) token as theft, revoking
 * the whole session. So refreshes must never overlap: one in flight per tab, and a Web Lock
 * serialises them across tabs (the cookie is shared, so the next tab sends the new one).
 */
import type { TokenResponse } from "./api/types";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export interface Session {
  accessToken: string;
  expiresAt: number; // epoch ms
  workspaceId: string;
  role: string;
}

type Listener = (session: Session | null) => void;

let current: Session | null = null;
let inflight: Promise<Session | null> | null = null;
const listeners = new Set<Listener>();

export function getSession(): Session | null {
  return current;
}

export function subscribe(listener: Listener): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function setSession(tokens: TokenResponse | null): Session | null {
  current = tokens
    ? {
        accessToken: tokens.access_token,
        expiresAt: Date.now() + tokens.expires_in * 1000,
        workspaceId: tokens.workspace_id,
        role: tokens.role,
      }
    : null;
  listeners.forEach((l) => l(current));
  return current;
}

async function withLock<T>(fn: () => Promise<T>): Promise<T> {
  if (typeof navigator !== "undefined" && navigator.locks) {
    return navigator.locks.request("creatoros-refresh", fn);
  }
  return fn();
}

/** Exchange the refresh cookie for a new access token. Resolves to null when signed out. */
export function refreshSession(): Promise<Session | null> {
  if (inflight) return inflight;
  inflight = withLock(async () => {
    const res = await fetch(`${API_URL}/auth/refresh`, { method: "POST", credentials: "include" });
    if (!res.ok) return setSession(null);
    return setSession((await res.json()) as TokenResponse);
  }).finally(() => {
    inflight = null;
  });
  return inflight;
}

/** A valid access token, refreshing first if it expires within a minute. */
export async function accessToken(): Promise<string | null> {
  if (current && current.expiresAt - Date.now() > 60_000) return current.accessToken;
  return (await refreshSession())?.accessToken ?? null;
}

export async function signOut(): Promise<void> {
  try {
    await fetch(`${API_URL}/auth/logout`, { method: "POST", credentials: "include" });
  } finally {
    setSession(null);
  }
}
