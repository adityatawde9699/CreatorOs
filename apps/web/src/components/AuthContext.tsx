"use client";

import { createContext, useContext } from "react";

import type { MeResponse, WorkspaceOut } from "@/lib/api/types";

export interface Auth {
  me: MeResponse;
  workspace: WorkspaceOut;
  role: string;
  canWrite: boolean;
  isOwner: boolean;
  reloadMe: () => Promise<void>;
  switchWorkspace: (id: string) => Promise<void>;
}

export const AuthContext = createContext<Auth | null>(null);

export function useAuth(): Auth {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error("useAuth must be used inside the signed-in app layout");
  return auth;
}
