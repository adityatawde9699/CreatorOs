export const SIGNAL_LABEL: Record<string, string> = {
  content: "Content (AI estimate)",
  qa: "Question and answer",
  emphasis: "Emphasis",
  energy: "Loudness spike",
  topic: "Topic",
  keywords: "Your keywords",
  laughter: "Laughter and applause",
};

export const SIGNAL_ORDER = ["content", "qa", "emphasis", "energy", "topic", "keywords", "laughter"];

export const CATEGORY_LABEL: Record<string, string> = {
  insight: "Insight",
  story: "Story",
  humour: "Humour",
  hook: "Hook",
};

export const CLIP_STATUS_LABEL: Record<string, string> = {
  candidate: "Candidate",
  favourite: "Favourite",
  rejected: "Rejected",
  approved: "Approved",
};

export const CLIP_STATUS_TONE: Record<string, string> = {
  candidate: "",
  favourite: "badge-info",
  rejected: "badge-danger",
  approved: "badge-ok",
};

export function bySignalOrder<T>(entries: [string, T][]): [string, T][] {
  return [...entries].sort((a, b) => SIGNAL_ORDER.indexOf(a[0]) - SIGNAL_ORDER.indexOf(b[0]));
}
