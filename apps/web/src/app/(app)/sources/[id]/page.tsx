import type { Metadata } from "next";
import { Suspense } from "react";

import { SourceDetailView } from "@/views/SourceDetailView";

export const metadata: Metadata = { title: "Source" };

export default function SourcePage() {
  // The id is only known at request time, so the view (which reads it) sits in Suspense.
  return (
    <Suspense fallback={<p className="muted">Loading source…</p>}>
      <SourceDetailView />
    </Suspense>
  );
}
