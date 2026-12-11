"use client";

import { useEffect, useRef } from "react";

import { formatClock } from "@/lib/format";
import type { Waveform as Peaks } from "@/lib/media";

/** The whole recording's waveform with a playhead; click or use arrow keys to seek. */
export function Waveform({
  peaks,
  duration,
  time,
  onSeek,
}: {
  peaks: Peaks;
  duration: number;
  time: number;
  onSeek: (seconds: number) => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);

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
      const played = style.getPropertyValue("--wave-played").trim() || "#2b4c7e";
      const rest = style.getPropertyValue("--wave").trim() || "#9aa7b8";
      const mid = height / 2;
      // Scale to the loudest peak so quiet recordings are still readable (display only).
      let loudest = 1;
      for (const v of peaks.data) loudest = Math.max(loudest, Math.abs(v));
      const scale = (mid * 0.95) / loudest;
      const per = peaks.length / width;
      const head = duration > 0 ? (time / duration) * width : 0;
      for (let x = 0; x < width; x++) {
        let lo = 0;
        let hi = 0;
        const from = Math.floor(x * per);
        const to = Math.max(from + 1, Math.floor((x + 1) * per));
        for (let i = from; i < to && i < peaks.length; i++) {
          lo = Math.min(lo, peaks.data[2 * i]);
          hi = Math.max(hi, peaks.data[2 * i + 1]);
        }
        const top = mid - hi * scale;
        const bottom = mid - lo * scale;
        ctx.fillStyle = x <= head ? played : rest;
        ctx.fillRect(x, top, 1, Math.max(1, bottom - top));
      }
      ctx.fillStyle = played;
      ctx.fillRect(Math.min(width - 2, head), 0, 2, height);
    };
    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(el);
    return () => observer.disconnect();
  }, [peaks, duration, time]);

  function seekFromPointer(event: React.MouseEvent<HTMLCanvasElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    onSeek(Math.max(0, Math.min(duration, ((event.clientX - rect.left) / rect.width) * duration)));
  }

  function seekFromKey(event: React.KeyboardEvent<HTMLCanvasElement>) {
    const step = event.shiftKey ? 30 : 5;
    if (event.key === "ArrowRight") onSeek(Math.min(duration, time + step));
    else if (event.key === "ArrowLeft") onSeek(Math.max(0, time - step));
    else return;
    event.preventDefault();
  }

  return (
    <canvas
      ref={canvas}
      className="waveform"
      role="slider"
      tabIndex={0}
      aria-label="Position in the recording"
      aria-valuemin={0}
      aria-valuemax={Math.round(duration)}
      aria-valuenow={Math.round(time)}
      aria-valuetext={`${formatClock(time)} of ${formatClock(duration)}`}
      onClick={seekFromPointer}
      onKeyDown={seekFromKey}
    />
  );
}
