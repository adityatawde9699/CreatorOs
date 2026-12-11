/** Clip spans snapped to words, mirroring the API (creatoros/moments/review.py) so the editor
 * shows exactly the span the server will save. */

export interface TimedWord {
  w: string;
  s: number;
  e: number;
}

const LEAD_IN = 0.25;
const TAIL = 0.4;
export const MIN_CLIP_SECONDS = 1;
export const MAX_CLIP_SECONDS = 600;

const round = (x: number) => Math.round(x * 1000) / 1000;

export function nearest(values: number[], target: number): number {
  let lo = 0;
  let hi = values.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (values[mid] < target) lo = mid + 1;
    else hi = mid;
  }
  if (lo === 0) return 0;
  if (lo === values.length) return values.length - 1;
  return values[lo] - target < target - values[lo - 1] ? lo : lo - 1;
}

export interface Snapped {
  start: number;
  end: number;
  first: number; // index of the first word inside
  last: number;
}

/** Nearest word start and word end, plus lead-in and tail kept inside the pauses. */
export function snap(words: TimedWord[], start: number, end: number, duration: number): Snapped {
  const limit = duration || Math.max(end, words.at(-1)?.e ?? end);
  start = Math.max(0, Math.min(start, limit));
  end = Math.max(0, Math.min(end, limit));
  if (words.length === 0) return { start: round(start), end: round(end), first: -1, last: -1 };
  const first = nearest(
    words.map((w) => w.s),
    start,
  );
  const last = Math.max(
    first,
    nearest(
      words.map((w) => w.e),
      end,
    ),
  );
  return fromWords(words, first, last, limit);
}

/** The span covering words `first`..`last`, with the same padding as `snap`. */
export function fromWords(words: TimedWord[], first: number, last: number, limit: number): Snapped {
  const before = first > 0 ? words[first - 1].e : 0;
  const after = last + 1 < words.length ? words[last + 1].s : limit;
  const s = Math.max(before, words[first].s - LEAD_IN, 0);
  const e = Math.min(Math.max(after, words[last].e), words[last].e + TAIL, limit);
  return { start: round(s), end: round(Math.max(e, s + 0.1)), first, last };
}

export function lengthProblem(start: number, end: number): string | null {
  const length = end - start;
  if (length < MIN_CLIP_SECONDS) return `A clip must be at least ${MIN_CLIP_SECONDS} second long.`;
  if (length > MAX_CLIP_SECONDS) return `A clip can be at most ${MAX_CLIP_SECONDS / 60} minutes long.`;
  return null;
}
