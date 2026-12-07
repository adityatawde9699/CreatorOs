export const SOURCE_STATUS_LABEL: Record<string, string> = {
  queued: "Queued",
  processing: "Indexing",
  ready: "Ready",
  needs_ocr: "Needs OCR",
  failed: "Failed",
};

export function sourceStatusLabel(status: string): string {
  return SOURCE_STATUS_LABEL[status] ?? status;
}
