"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export interface Loaded<T> {
  data: T | undefined;
  error: string | null;
  loading: boolean;
  reload: () => Promise<void>;
}

/**
 * Runs `load` on mount and whenever `key` changes; `reload` re-runs it on demand. `load`
 * returns the data or throws an Error whose message is safe to show.
 */
export function useLoad<T>(load: () => Promise<T>, key: string): Loaded<T> {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const loader = useRef(load);
  useEffect(() => {
    loader.current = load;
  });

  const reload = useCallback(async () => {
    try {
      setData(await loader.current());
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load data.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    loader
      .current()
      .then((value) => {
        if (!active) return;
        setData(value);
        setError(null);
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof Error ? err.message : "Could not load data.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [key]);

  return { data, error, loading, reload };
}

/** Unwrap an openapi-fetch result, throwing a displayable error on failure. */
export function must<T>(
  result: { data?: T; error?: unknown; response: Response },
  what: string,
): T {
  if (result.data !== undefined) return result.data;
  const detail =
    result.error && typeof result.error === "object" && "detail" in result.error
      ? (result.error as { detail: unknown }).detail
      : null;
  throw new Error(
    typeof detail === "string" ? detail : `Could not load ${what} (HTTP ${result.response.status}).`,
  );
}
