"use client";

import { useEffect, useRef, useState } from "react";

import type { Waveform as Peaks } from "@/lib/media";

type Edge = "start" | "end";
const GRAB_PX = 10;

/** A zoomed stretch of the waveform with the clip's span shaded and a handle at each edge.
 * Drag a handle to move that edge; click elsewhere to move the playhead. Buttons beside it
 * give the same control from the keyboard. */
export function ZoomWave({
  peaks,
  from,
  to,
  start,
  end,
  time,
  words,
  onDrag,
  onSeek,
}: {
  peaks: Peaks | null;
  from: number;
  to: number;
  start: number;
  end: number;
  time: number;
  words: { s: number; e: number }[];
  onDrag: (edge: Edge, seconds: number) => void;
  onSeek: (seconds: number) => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [dragging, setDragging] = useState<Edge | null>(null);
  const span = Math.max(0.001, to - from);

  useEffect(() => {
    const el = canvas.current;
    if (!el) return;
    const draw = () => {
      const ratio = window.devicePixelRatio || 1;
      const width = el.clientWidth;
      const height = el.clientHeight;
      el.width = Math.round(width * ratio);
      el.height = Math.round(height * ratio);
      const ctx = el.getContext("2d");
      if (!ctx) return;
      ctx.scale(ratio, ratio);
      const style = getComputedStyle(el);
      const accent = style.getPropertyValue("--wave-played").trim() || "#2b4c7e";
      const rest = style.getPropertyValue("--wave").trim() || "#9aa7b8";
      const shade = style.getPropertyValue("--clip-shade").trim() || "rgba(43,76,126,0.15)";
      const x = (t: number) => ((t - from) / span) * width;
      const mid = (height - 10) / 2;

      ctx.fillStyle = shade;
      ctx.fillRect(x(start), 0, x(end) - x(start), height);
      // word boundaries: small ticks along the bottom, so snapping is visible
      ctx.fillStyle = rest;
      for (const w of words) {
        if (w.e < from || w.s > to) continue;
        ctx.fillRect(x(w.s), height - 8, Math.max(1, x(w.e) - x(w.s)), 3);
      }
      if (peaks) {
        const perSecond = peaks.sample_rate / peaks.samples_per_pixel;
        let loudest = 1;
        for (const v of peaks.data) loudest = Math.max(loudest, Math.abs(v));
        const scale = (mid * 0.95) / loudest;
        for (let px = 0; px < width; px++) {
          const t0 = from + (px / width) * span;
          const t1 = from + ((px + 1) / width) * span;
          const a = Math.floor(t0 * perSecond);
          const b = Math.max(a + 1, Math.floor(t1 * perSecond));
          let lo = 0;
          let hi = 0;
          for (let i = a; i < b && i < peaks.length; i++) {
            lo = Math.min(lo, peaks.data[2 * i]);
            hi = Math.max(hi, peaks.data[2 * i + 1]);
          }
          const inside = t0 >= start && t0 <= end;
          ctx.fillStyle = inside ? accent : rest;
          ctx.fillRect(px, mid - hi * scale, 1, Math.max(1, (hi - lo) * scale));
        }
      }
      ctx.fillStyle = accent;
      for (const edge of [start, end]) ctx.fillRect(x(edge) - 1.5, 0, 3, height);
      if (time >= from && time <= to) {
        ctx.fillStyle = style.getPropertyValue("--text").trim() || "#222";
        ctx.fillRect(x(time), 0, 1, height);
      }
    };
    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(el);
    return () => observer.disconnect();
  }, [peaks, from, to, span, start, end, time, words]);

  function seconds(event: React.PointerEvent<HTMLCanvasElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    return from + ((event.clientX - rect.left) / rect.width) * span;
  }

  function down(event: React.PointerEvent<HTMLCanvasElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    const px = event.clientX - rect.left;
    const at = (t: number) => ((t - from) / span) * rect.width;
    const edge: Edge | null =
      Math.abs(px - at(start)) <= GRAB_PX ? "start" : Math.abs(px - at(end)) <= GRAB_PX ? "end" : null;
    if (edge) {
      event.currentTarget.setPointerCapture(event.pointerId);
      setDragging(edge);
    } else {
      onSeek(seconds(event));
    }
  }

  function move(event: React.PointerEvent<HTMLCanvasElement>) {
    if (dragging) onDrag(dragging, seconds(event));
  }

  return (
    <canvas
      ref={canvas}
      className={`zoomwave${dragging ? " zoomwave-dragging" : ""}`}
      aria-label="Zoomed waveform of the clip. Drag an edge to trim; use the buttons below from the keyboard."
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={() => setDragging(null)}
      onPointerCancel={() => setDragging(null)}
    />
  );
}
