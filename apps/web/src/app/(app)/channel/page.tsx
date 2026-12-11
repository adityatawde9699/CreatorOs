import type { Metadata } from "next";

import { ChannelView } from "@/views/ChannelView";

export const metadata: Metadata = { title: "Channel" };

export default function ChannelPage() {
  return <ChannelView />;
}
