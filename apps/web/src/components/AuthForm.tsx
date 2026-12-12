"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { api, errorMessage } from "@/lib/api/client";
import { getSession, refreshSession, setSession } from "@/lib/session";

import { Notice } from "./ui";

const HOME = "/files";

export function AuthForm({ mode }: { mode: "login" | "signup" }) {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const signup = mode === "signup";

  // Already signed in: there is nothing to do here.
  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const session = getSession() ?? (await refreshSession());
        if (active && session) router.replace(HOME);
      } catch {
        // The API can't be reached; submitting the form says so.
      }
    })();
    return () => {
      active = false;
    };
  }, [router]);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const element = event.currentTarget;
    const form = new FormData(element);
    const email = String(form.get("email"));
    const password = String(form.get("password"));
    setBusy(true);
    setError(null);
    const result = signup
      ? await api.POST("/auth/signup", {
          body: {
            email,
            password,
            display_name: String(form.get("display_name")),
            workspace_name: String(form.get("workspace_name")),
          },
        })
      : await api.POST("/auth/login", { body: { email, password } });
    setBusy(false);
    if (!result.data) {
      setError(errorMessage(result.error, signup ? "Could not create the account." : "Could not sign in."));
      return;
    }
    element.reset(); // the page stays in memory while hidden; don't keep the password in it
    setSession(result.data);
    router.replace(HOME);
  }

  return (
    <>
      <div className="card">
        <form className="form" method="post" onSubmit={onSubmit} noValidate={false}>
          <h1 style={{ fontSize: "1.2rem" }}>{signup ? "Create your account" : "Sign in"}</h1>
          {error ? <Notice tone="error">{error}</Notice> : null}
          {signup ? (
            <div className="field">
              <label htmlFor="display_name">Your name</label>
              <input id="display_name" name="display_name" type="text" required maxLength={120} autoComplete="name" />
            </div>
          ) : null}
          <div className="field">
            <label htmlFor="email">Email</label>
            <input id="email" name="email" type="email" required autoComplete="email" />
          </div>
          <div className="field">
            <label htmlFor="password">Password</label>
            <input
              id="password"
              name="password"
              type="password"
              required
              minLength={signup ? 10 : 1}
              maxLength={128}
              autoComplete={signup ? "new-password" : "current-password"}
              aria-describedby={signup ? "password-hint" : undefined}
            />
            {signup ? (
              <span id="password-hint" className="hint">
                At least 10 characters.
              </span>
            ) : null}
          </div>
          {signup ? (
            <div className="field">
              <label htmlFor="workspace_name">Workspace name</label>
              <input id="workspace_name" name="workspace_name" type="text" required maxLength={120} />
              <span className="hint">Your channel, studio or team. You can add more later.</span>
            </div>
          ) : null}
          <button type="submit" className="btn btn-primary btn-block" disabled={busy}>
            {busy ? "Please wait…" : signup ? "Create account" : "Sign in"}
          </button>
        </form>
      </div>
      <p className="muted" style={{ textAlign: "center", fontSize: "0.9rem" }}>
        {signup ? (
          <>
            Already have an account? <Link href="/login">Sign in</Link>
          </>
        ) : (
          <>
            New to CreatorOS? <Link href="/signup">Create an account</Link>
          </>
        )}
      </p>
    </>
  );
}
