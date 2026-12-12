"use client";

import { createContext, useContext, useEffect, useState } from "react";

type Crumbs = { title: string | null; setTitle: (t: string | null) => void };

const CrumbContext = createContext<Crumbs>({ title: null, setTitle: () => undefined });

export function CrumbProvider({ children }: { children: React.ReactNode }) {
  const [title, setTitle] = useState<string | null>(null);
  return <CrumbContext.Provider value={{ title, setTitle }}>{children}</CrumbContext.Provider>;
}

/** The current page's title, shown as the last crumb in the top bar. */
export function useCrumb(title: string) {
  const { setTitle } = useContext(CrumbContext);
  useEffect(() => {
    setTitle(title);
    return () => setTitle(null);
  }, [title, setTitle]);
}

export function useCrumbTitle(): string | null {
  return useContext(CrumbContext).title;
}
