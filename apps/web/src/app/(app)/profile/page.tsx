import type { Metadata } from "next";

import { ProfilesView } from "@/views/ProfilesView";

export const metadata: Metadata = { title: "Profile" };

export default function ProfilePage() {
  return <ProfilesView />;
}
