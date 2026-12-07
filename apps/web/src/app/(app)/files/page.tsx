import type { Metadata } from "next";

import { FilesView } from "@/views/FilesView";

export const metadata: Metadata = { title: "Files" };

export default function FilesPage() {
  return <FilesView />;
}
