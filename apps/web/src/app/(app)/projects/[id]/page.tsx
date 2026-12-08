import type { Metadata } from "next";
import { Suspense } from "react";

import { ProjectDetailView } from "@/views/ProjectDetailView";

export const metadata: Metadata = { title: "Project" };

export default function ProjectPage() {
  // The id is only known at request time, so the view (which reads it) sits in Suspense.
  return (
    <Suspense fallback={<p className="muted">Loading project…</p>}>
      <ProjectDetailView />
    </Suspense>
  );
}
