"use client";

import { formatClock } from "@/lib/format";
import type { SpriteMeta } from "@/lib/media";

/** One thumbnail every `interval` seconds, cut from the sprite grid; each one seeks there. */
export function Thumbnails({
  url,
  meta,
  duration,
  onSeek,
}: {
  url: string;
  meta: SpriteMeta;
  duration: number;
  onSeek: (seconds: number) => void;
}) {
  const cells = Array.from({ length: meta.count }, (_, i) => i).filter((i) => i * meta.interval < duration);
  return (
    <ol className="thumbs" aria-label="Thumbnails">
      {cells.map((i) => {
        const at = i * meta.interval;
        return (
          <li key={i}>
            <button
              type="button"
              className="thumb"
              aria-label={`Go to ${formatClock(at)}`}
              title={formatClock(at)}
              onClick={() => onSeek(at)}
              style={{
                width: meta.cell_width,
                height: meta.cell_height,
                backgroundImage: `url("${url}")`,
                backgroundPosition: `-${(i % meta.columns) * meta.cell_width}px -${Math.floor(i / meta.columns) * meta.cell_height}px`,
              }}
            />
          </li>
        );
      })}
    </ol>
  );
}
