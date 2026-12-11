import type { Metadata } from "next";
import { Suspense } from "react";

import { MediaDetailView } from "@/views/MediaDetailView";

export const metadata: Metadata = { title: "Media" };

export default function MediaItemPage() {
  // The id is only known at request time, so the view (which reads it) sits in Suspense.
  return (
    <Suspense fallback={<p className="muted">Loading media…</p>}>
      <MediaDetailView />
    </Suspense>
  );
}
