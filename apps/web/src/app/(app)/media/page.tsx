import type { Metadata } from "next";

import { MediaView } from "@/views/MediaView";

export const metadata: Metadata = { title: "Media" };

export default function MediaPage() {
  return <MediaView />;
}
