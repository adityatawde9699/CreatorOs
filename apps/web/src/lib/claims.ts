export const CLAIM_TYPES = ["finding", "statistic", "definition", "causal", "limitation"] as const;
export type ClaimType = (typeof CLAIM_TYPES)[number];
export type ClaimStatus = "accepted" | "rejected" | "duplicate";

export const CLAIM_TYPE_LABEL: Record<ClaimType, string> = {
  finding: "Finding",
  statistic: "Statistic",
  definition: "Definition",
  causal: "Cause and effect",
  limitation: "Limitation",
};

export function claimTypeLabel(type: string): string {
  return CLAIM_TYPE_LABEL[type as ClaimType] ?? type;
}

export const EXTRACTION_STATUS_LABEL: Record<string, string> = {
  queued: "Queued",
  running: "Extracting",
  completed: "Done",
  failed: "Failed",
};

export function isActive(status: string | undefined): boolean {
  return status === "queued" || status === "running";
}
