"use client";

import { useState } from "react";

import { Notice } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ThumbnailDesign, ThumbnailOut } from "@/lib/api/types";

const POSITIONS = ["left", "right", "top", "bottom", "center"] as const;

export const DEFAULT_DESIGN: ThumbnailDesign = {
  text: "",
  position: "left",
  size: 150,
  color: "#FFFFFF",
  outline: true,
  band: false,
  zoom: 1,
  focus_x: 0.5,
  focus_y: 0.5,
};

/** A close preview in the browser (same font, same layout rules); the saved PNG is rendered
 * on the server and is what the checks measure. */
function LivePreview({ frameUrl, d, onFocus }: { frameUrl: string; d: ThumbnailDesign; onFocus: (x: number, y: number) => void }) {
  const z = d.zoom ?? 1;
  const fx = d.focus_x ?? 0.5;
  const fy = d.focus_y ?? 0.5;
  const pos = d.position ?? "left";
  const size = d.size ?? 150;
  return (
    <div
      className="thumb-live"
      role="img"
      aria-label="Thumbnail preview; click to set where the zoom centres"
      onClick={(e) => {
        const r = e.currentTarget.getBoundingClientRect();
        onFocus((e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height);
      }}
    >
      <div
        className="thumb-live-img"
        style={{ backgroundImage: `url(${frameUrl})`, transform: `scale(${z})`, transformOrigin: `${fx * 100}% ${fy * 100}%` }}
      />
      {d.text?.trim() ? (
        <div className={`thumb-live-text at-${pos}`} style={{ fontSize: `${(size / 1280) * 100}cqw` }}>
          <span
            className={d.band ? "band" : undefined}
            style={{
              color: d.color ?? "#FFFFFF",
              WebkitTextStroke: d.outline ? `${(Math.max(4, size / 16) / 1280) * 200}cqw ${isLight(d.color ?? "#FFFFFF") ? "#000" : "#fff"}` : undefined,
              paintOrder: "stroke fill",
            }}
          >
            {d.text}
          </span>
        </div>
      ) : null}
    </div>
  );
}

function isLight(hex: string): boolean {
  const n = parseInt(hex.slice(1), 16);
  const [r, g, b] = [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 140;
}

export function ThumbnailEditor({
  mediaId,
  frameId,
  frameUrl,
  existing,
  brandColours,
  onSaved,
  onCancel,
}: {
  mediaId: string;
  frameId: string | null;
  frameUrl: string;
  existing: ThumbnailOut | null;
  brandColours: string[];
  onSaved: () => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState(existing?.name ?? "Thumbnail");
  const [d, setD] = useState<ThumbnailDesign>(existing?.design ?? DEFAULT_DESIGN);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const set = (patch: Partial<ThumbnailDesign>) => setD((x) => ({ ...x, ...patch }));
  const words = (d.text ?? "").split(/\s+/).filter(Boolean).length;
  const colours = [...new Set([...brandColours, "#FFFFFF", "#000000", "#C7F36B", "#FFD23F"])];

  async function save() {
    setBusy(true);
    setError(null);
    const body = { name, frame_id: frameId, design: d };
    const res = existing
      ? await api.PUT("/thumbnails/{thumbnail_id}", { params: { path: { thumbnail_id: existing.id } }, body })
      : await api.POST("/media/{media_id}/thumbnails", { params: { path: { media_id: mediaId } }, body });
    setBusy(false);
    if (res.error) setError(errorMessage(res.error, "Could not save."));
    else onSaved();
  }

  return (
    <fieldset className="thumb-editor" disabled={busy}>
      <legend>{existing ? `Edit “${existing.name}”` : "New thumbnail"}</legend>
      <LivePreview frameUrl={frameUrl} d={d} onFocus={(x, y) => set({ focus_x: x, focus_y: y })} />
      <div className="thumb-controls">
        <label className="field">
          <span className="label">Name</span>
          <input type="text" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="field">
          <span className="label row">
            Text <span className={`counter${words > 4 ? " over" : ""}`}>{words} / 4 words</span>
          </span>
          <input type="text" value={d.text ?? ""} maxLength={60} onChange={(e) => set({ text: e.target.value })} />
        </label>
        <div className="field">
          <span className="label">Position</span>
          <div className="row" role="group" aria-label="Text position">
            {POSITIONS.map((p) => (
              <button key={p} type="button" className={`btn btn-sm${d.position === p ? " btn-on" : ""}`} aria-pressed={d.position === p} onClick={() => set({ position: p })}>
                {p[0].toUpperCase() + p.slice(1)}
              </button>
            ))}
          </div>
        </div>
        <label className="field">
          <span className="label">Text size {d.size}px</span>
          <input type="range" min={48} max={260} value={d.size ?? 150} onChange={(e) => set({ size: Number(e.target.value) })} />
        </label>
        <div className="field">
          <span className="label">Colour</span>
          <div className="row" role="group" aria-label="Text colour">
            {colours.map((c) => (
              <button
                key={c}
                type="button"
                className={`swatch-btn${d.color?.toUpperCase() === c.toUpperCase() ? " on" : ""}`}
                style={{ background: c }}
                aria-label={c}
                aria-pressed={d.color?.toUpperCase() === c.toUpperCase()}
                onClick={() => set({ color: c.toUpperCase() })}
              />
            ))}
          </div>
          {brandColours.length ? <span className="hint">The first {brandColours.length} are your brand colours.</span> : null}
        </div>
        <div className="row">
          <label className="check">
            <input type="checkbox" checked={!!d.outline} onChange={(e) => set({ outline: e.target.checked })} /> Outline
          </label>
          <label className="check">
            <input type="checkbox" checked={!!d.band} onChange={(e) => set({ band: e.target.checked })} /> Dark band behind text
          </label>
        </div>
        <label className="field">
          <span className="label">Zoom {(d.zoom ?? 1).toFixed(2)}x</span>
          <input type="range" min={1} max={1.8} step={0.05} value={d.zoom ?? 1} onChange={(e) => set({ zoom: Number(e.target.value) })} />
          <span className="hint">Click the preview to choose where the zoom centres.</span>
        </label>
        {error ? <Notice tone="error">{error}</Notice> : null}
        <div className="row">
          <button type="button" className="btn btn-primary" onClick={() => void save()}>
            Render and check
          </button>
          <button type="button" className="btn" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </div>
    </fieldset>
  );
}
