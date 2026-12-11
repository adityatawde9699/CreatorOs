"use client";

import { useEffect, useRef } from "react";

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: React.ReactNode;
  actions?: React.ReactNode;
}) {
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

export function StatusBadge({ status, label }: { status: string; label?: string }) {
  const tone = TONES[status];
  return <span className={`badge${tone ? ` badge-${tone}` : ""}`}>{label ?? status}</span>;
}

export function Progress({ value, label }: { value: number; label: string }) {
  const pct = Math.round(Math.max(0, Math.min(1, value)) * 100);
  return (
    <div
      className="progress"
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={pct}
    >
      <div className="progress-track">
        <div className="progress-fill" style={{ width: `${pct}%` }} />
      </div>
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
