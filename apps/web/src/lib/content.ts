export const AUDIENCES = ["general", "school", "undergraduate", "expert"] as const;
export const TONES = ["neutral", "conversational", "formal", "enthusiastic"] as const;
export const COMPLEXITIES = ["simple", "moderate", "advanced"] as const;

export const AUDIENCE_LABEL: Record<string, string> = {
  general: "General public",
  school: "School students",
  undergraduate: "Undergraduates",
  expert: "Experts",
};

export const PROBLEM_LABEL: Record<string, string> = {
  unknown_claim: "Cites a claim that is not in the plan",
  outside_section: "Cites a claim outside the section it was planned for",
  number_not_in_cited_claims: "States a number that none of the sentence's cited claims contains",
  truncated: "The model stopped at its length limit; the text may be cut off",
};

export function isRunning(status: string | undefined): boolean {
  return status === "queued" || status === "running";
}

/** Split text into plain parts and citation markers like [C3] or [C3, C7]. */
export function splitMarkers(text: string): (string | number[])[] {
  const out: (string | number[])[] = [];
  const pattern = /\[(C\d+(?:\s*[,;]\s*C\d+)*)\]/g;
  let last = 0;
  for (const m of text.matchAll(pattern)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(Array.from(m[1].matchAll(/C(\d+)/g), (x) => Number(x[1])));
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}
