import type { Metadata } from "next";

import { ProvidersView } from "@/views/ProvidersView";

export const metadata: Metadata = { title: "AI providers" };

export default function ProvidersPage() {
  return <ProvidersView />;
}
