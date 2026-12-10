/** Verdicts from most to least trustworthy (matches the API's order). */
export const VERDICTS = [
  "supported",
  "partially_supported",
  "unable_to_verify",
  "unsupported",
  "contradicted",
] as const;

export const VERDICT_LABEL: Record<string, string> = {
  supported: "Supported",
  partially_supported: "Partly supported",
  unable_to_verify: "Can't verify",
  unsupported: "Unsupported",
  contradicted: "Contradicted",
};

export const VERDICT_TONE: Record<string, "ok" | "warn" | "danger" | undefined> = {
  supported: "ok",
  partially_supported: "warn",
  unable_to_verify: undefined,
  unsupported: "danger",
  contradicted: "danger",
};

export const CHECK_LABEL: Record<string, string> = {
  number_not_in_evidence: "Number not in the evidence",
  unit_mismatch: "Different unit in the evidence",
  year_from_a_name: "Year taken from a name",
  scope_broadened: "Scope widened",
  hedge_dropped: "Hedge dropped",
  unknown_citation: "Unknown citation",
};

export const SENTENCE_STATUS: Record<string, string> = {
  no_claims: "No factual claim found",
  question: "A question, not a claim",
  failed: "The model's answer for this sentence could not be read",
  pending: "Not checked yet",
};
