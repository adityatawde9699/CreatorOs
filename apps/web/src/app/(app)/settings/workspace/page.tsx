import type { Metadata } from "next";

import { WorkspaceView } from "@/views/WorkspaceView";

export const metadata: Metadata = { title: "Workspace" };

export default function WorkspacePage() {
  return <WorkspaceView />;
}
