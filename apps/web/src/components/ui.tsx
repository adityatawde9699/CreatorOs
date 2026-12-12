"use client";

import { useEffect, useRef } from "react";

import { useCrumb } from "./Breadcrumb";

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: React.ReactNode;
  actions?: React.ReactNode;
}) {
  useCrumb(title);
  return (
    <header className="page-header">
      <div>
        <h1>{title}</h1>
        {description ? <p className="muted">{description}</p> : null}
      </div>
      {actions ? <div className="row">{actions}</div> : null}
    </header>
  );
}

const TONES: Record<string, string> = {
  succeeded: "ok",
  verified: "ok",
  running: "info",
  queued: "",
  pending: "",
  uploaded: "info",
  failed: "danger",
  rejected: "danger",
  cancelled: "warn",
  aborted: "warn",
  ready: "ok",
  processing: "info",
  rendering: "info",
  needs_ocr: "warn",
};

const RUNNING = new Set(["running", "uploaded", "processing", "rendering"]);
const STOPPED = new Set(["cancelled", "aborted"]);

export function StatusBadge({ status, label }: { status: string; label?: string }) {
  const cls = RUNNING.has(status) ? "badge-run" : STOPPED.has(status) ? "badge-stop" : TONES[status] ? `badge-${TONES[status]}` : "";
  return <span className={`badge${cls ? ` ${cls}` : ""}`}>{label ?? status}</span>;
}

/** A value read as a test strip: stepped exposures, lit up to the value. The state is carried by
 * form as well as colour: running steps are open outlines, a selected strip burns in the accent,
 * a rejected one is struck through. */
export function TestStrip({
  value,
  steps = 10,
  state = "done",
  wide = false,
  label,
}: {
  value: number;
  steps?: number;
  state?: "done" | "selected" | "running" | "failed" | "rejected";
  wide?: boolean;
  label?: string;
}) {
  const v = Math.max(0, Math.min(1, value));
  // A failure always shows where it stopped, even at the first step, so it never looks unexposed.
  const lit = state === "failed" ? Math.max(1, Math.round(v * steps)) : Math.round(v * steps);
  const cls = { done: "", selected: " sel", running: " run", failed: " fail struck", rejected: " struck" }[state];
  return (
    <span className={`strip${cls}${wide ? " wide" : ""}`} aria-hidden={label ? undefined : true} aria-label={label} role={label ? "img" : undefined}>
      {Array.from({ length: steps }, (_, i) => (
        <i key={i} className={i < lit ? "on" : undefined} style={i < lit ? { opacity: 0.55 + (0.45 * (i + 1)) / Math.max(1, lit) } : undefined} />
      ))}
    </span>
  );
}

export function Progress({ value, label }: { value: number; label: string }) {
  const pct = Math.round(Math.max(0, Math.min(1, value)) * 100);
  return (
    <div className="progress" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
      <TestStrip value={value} steps={20} state="running" wide />
      <span className="progress-label">{pct}%</span>
    </div>
  );
}

export function Notice({
  tone,
  children,
}: {
  tone: "error" | "ok" | "info" | "warn";
  children: React.ReactNode;
}) {
  return (
    <div className={`notice notice-${tone}`} role={tone === "error" ? "alert" : "status"}>
      {children}
    </div>
  );
}

/** A modal confirmation using the native <dialog> (focus is trapped and Escape closes it). */
export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  danger,
  busy,
  onConfirm,
  onClose,
}: {
  open: boolean;
  title: string;
  children: React.ReactNode;
  confirmLabel: string;
  danger?: boolean;
  busy?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);
  // Close if the page is hidden by a navigation (Activity keeps it mounted).
  useEffect(() => () => ref.current?.close(), []);

  return (
    <dialog ref={ref} onClose={onClose} aria-labelledby="confirm-title">
      <div className="stack" style={{ gap: 16 }}>
        <h2 id="confirm-title">{title}</h2>
        <div className="muted">{children}</div>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button
            type="button"
            className={danger ? "btn btn-danger btn-solid" : "btn btn-primary"}
            onClick={onConfirm}
            disabled={busy}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </dialog>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <div className="empty">{children}</div>;
}
