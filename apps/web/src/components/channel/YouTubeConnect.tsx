"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { ConfirmDialog, Notice, Progress, StatusBadge } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import { formatDate } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";
import { must, useLoad } from "@/lib/useLoad";

// What each fixed result word from the OAuth callback means.
const RESULT: Record<string, string> = {
  denied: "You cancelled on Google's screen. Nothing was connected.",
  refused: "Google refused the request. Nothing was connected.",
  expired: "That sign-in expired, was already used, or began in another browser. Start again here.",
  missing_scope: "Both permissions are needed. Connect again and leave both boxes ticked on Google's screen.",
  no_refresh_token: "Google didn't grant lasting access. Connect again.",
  no_channel: "That Google account has no YouTube channel. Choose the account that owns yours.",
  other_channel: "That is a different YouTube channel. Disconnect the current one first.",
  bad_client: "Google didn't recognise this server's client ID or secret. Check both in apps/api/.env and restart the API.",
  api_refused: "Google accepted the sign-in but the YouTube API refused. Check that the YouTube Data API v3 is enabled in your Google Cloud project.",
  google_unavailable: "Google couldn't be reached. Try again in a moment.",
  reconnect: "Google didn't accept the sign-in code. Start again here.",
  not_owner: "Only a workspace owner can connect YouTube.",
};

/** The outcome of a trip to Google's consent screen. */
export function ConnectResult() {
  const result = useSearchParams().get("youtube");
  if (!result) return null;
  if (result === "connected") return <Notice tone="ok">YouTube is connected.</Notice>;
  return <Notice tone="error">{RESULT[result] ?? "Connecting didn't finish. Nothing was connected."}</Notice>;
}

/** Read-only access to the creator's channel: connect, sync, reconnect, disconnect. */
export function YouTubeConnect({ onSynced }: { onSynced: () => void }) {
  const { isOwner } = useAuth();
  const conn = useLoad(async () => must(await api.GET("/channel/connection"), "YouTube connection"), "youtube-connection");
  const c = conn.data;
  const job = useJobStream(c?.sync_job_id ?? null);
  const finished = job !== null && TERMINAL.has(job.status);
  const reload = conn.reload;
  useEffect(() => {
    if (!finished) return;
    void reload();
    onSynced();
  }, [finished, reload, onSynced]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [confirm, setConfirm] = useState(false);

  async function connect() {
    setBusy(true);
    setError(null);
    const { data, error: err } = await api.POST("/channel/connection/start");
    if (data) window.location.assign(data.url);
    else {
      setBusy(false);
      setError(errorMessage(err, "Could not start connecting."));
    }
  }

  async function sync() {
    setBusy(true);
    setError(null);
    const { error: err } = await api.POST("/channel/connection/sync");
    if (err) setError(errorMessage(err, "Could not start a sync."));
    await reload();
    setBusy(false);
  }

  async function disconnect() {
    setBusy(true);
    const { data, error: err } = await api.DELETE("/channel/connection");
    setBusy(false);
    setConfirm(false);
    if (!data) setError(errorMessage(err, "Could not disconnect."));
    else
      setNote(
        data.revoked_at_google
          ? "Disconnected. Google has revoked the access, and the data read from YouTube is deleted."
          : "Disconnected here and the data is deleted, but Google didn't confirm. Remove CreatorOS at myaccount.google.com/permissions too.",
      );
    await reload();
    onSynced();
  }

  if (conn.error) return <Notice tone="error">{conn.error}</Notice>;
  if (!c) return null;
  const syncing = !!c.sync_job_id && !finished;
  return (
    <section className="card stack" aria-labelledby="youtube-heading">
      <div className="card-header">
        <h2 id="youtube-heading">YouTube connection</h2>
        {c.status === "active" ? <StatusBadge status="ready" label="Connected" /> : null}
        {c.status === "reconnect" ? <span className="badge badge-warn">Reconnect needed</span> : null}
      </div>
      {note ? <Notice tone="ok">{note}</Notice> : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
      {c.status === "none" ? (
        <p className="muted">
          Read your public videos and their daily views, watch time, likes, comments, shares and subscribers straight from YouTube.
          Access is read-only: CreatorOS can&apos;t post, change or delete anything.
        </p>
      ) : (
        <p>
          <strong>{c.channel_title}</strong>{" "}
          <span className="subtle">
            connected {formatDate(c.connected_at)} · {c.last_synced_at ? `last synced ${formatDate(c.last_synced_at)}` : "not synced yet"}
          </span>
        </p>
      )}
      {c.status === "reconnect" ? (
        <Notice tone="warn">
          Google no longer accepts this connection, so numbers have stopped updating. While your Google project is in Testing mode, Google
          ends access after 7 days. Reconnecting keeps your data.
        </Notice>
      ) : null}
      {syncing ? <Progress value={job?.progress ?? 0} label={job?.step ?? "Waiting to sync"} /> : null}
      {syncing && job?.step ? <p className="subtle">{job.step}</p> : null}
      {c.sync_error && !syncing && c.status === "active" ? <Notice tone="error">{c.sync_error}</Notice> : null}
      {c.status === "active" && c.last_synced_at && !c.videos && !syncing ? (
        <Notice tone="info">
          This channel has no public videos yet. They&apos;ll appear here after you publish. If your videos are on another channel, disconnect
          and connect again, choosing that channel on Google&apos;s screen.
        </Notice>
      ) : null}
      {c.status !== "none" ? (
        <p className="subtle">
          Syncs once a day. YouTube publishes the latest days late, so they appear in a later sync. Thumbnail impressions and click-through
          rate aren&apos;t part of this API; import them from YouTube Studio.
        </p>
      ) : null}
      {isOwner ? (
        <div className="row">
          {c.status !== "active" ? (
            <button type="button" className="btn btn-primary" disabled={busy || !c.configured} onClick={() => void connect()}>
              {c.status === "reconnect" ? "Reconnect YouTube" : "Connect YouTube"}
            </button>
          ) : (
            <button type="button" className="btn" disabled={busy || syncing} onClick={() => void sync()}>
              Sync now
            </button>
          )}
          {c.status !== "none" ? (
            <button type="button" className="btn btn-ghost btn-danger" disabled={busy} onClick={() => setConfirm(true)}>
              Disconnect
            </button>
          ) : null}
        </div>
      ) : (
        <p className="subtle">Only a workspace owner can change this connection.</p>
      )}
      {!c.configured ? (
        <p className="subtle">This server has no Google OAuth client yet. The operator sets one up in apps/api/.env.</p>
      ) : null}
      <ConfirmDialog
        open={confirm}
        title="Disconnect YouTube?"
        confirmLabel="Disconnect"
        danger
        busy={busy}
        onConfirm={() => void disconnect()}
        onClose={() => setConfirm(false)}
      >
        Google access is revoked, and everything read from YouTube is deleted, including topics and formats on videos that only came from
        there. Numbers you imported from files stay.
      </ConfirmDialog>
    </section>
  );
}
