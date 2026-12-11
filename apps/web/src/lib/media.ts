import type { MediaOut } from "./api/types";

export const MEDIA_STATUS_LABEL: Record<string, string> = {
  queued: "Queued",
  processing: "Processing",
  running: "Running",
  ready: "Ready",
  failed: "Failed",
};

export function mediaStatusLabel(status: string): string {
  return MEDIA_STATUS_LABEL[status] ?? status;
}

export function describeMedia(m: MediaOut): string {
  if (m.kind === "video") {
    const fps = m.frame_rate ? ` · ${Math.round(m.frame_rate * 100) / 100} fps` : "";
    return `${m.width}×${m.height}${fps}`;
  }
  if (m.kind === "audio") return `Audio${m.sample_rate ? ` · ${m.sample_rate / 1000} kHz` : ""}`;
  return "—";
}

export interface Waveform {
  sample_rate: number;
  samples_per_pixel: number;
  length: number;
  data: number[];
}

export interface SpriteMeta {
  interval: number;
  count: number;
  columns: number;
  rows: number;
  cell_width: number;
  cell_height: number;
}

const CONTAINERS: [string, string][] = [
  ["mov,mp4", "MP4 / QuickTime"],
  ["matroska", "Matroska / WebM"],
  ["mp3", "MP3"],
  ["wav", "WAV"],
];

/** ffprobe's format list ("mov,mp4,m4a,3gp,3g2,mj2") as a readable name. */
export function containerName(format: string | null | undefined): string {
  if (!format) return "—";
  return CONTAINERS.find(([prefix]) => format.startsWith(prefix))?.[1] ?? format;
}

export const DERIVED_ORDER = ["proxy", "audio", "waveform", "sprite", "poster"];
