import type { Metadata } from "next";

import { JobsView } from "@/views/JobsView";

export const metadata: Metadata = { title: "Jobs" };

export default function JobsPage() {
  return <JobsView />;
}
