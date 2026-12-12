import type { Metadata } from "next";

import { PublishingView } from "@/views/PublishingView";

export const metadata: Metadata = { title: "Publishing" };

export default function PublishingPage() {
  return <PublishingView />;
}
