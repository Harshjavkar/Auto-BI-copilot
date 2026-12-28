"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "./api";

type Result<T> = { path: string; attempt: number; data?: T; error?: string };

/** GET `path`, refetching when it changes or `reload` is called. */
export function useApi<T>(path: string) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<Result<T> | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const settle = (outcome: { data?: T; error?: string }) => {
      if (!controller.signal.aborted) setResult({ path, attempt, ...outcome });
    };
    api<T>(path, { signal: controller.signal }).then(
      (data) => settle({ data }),
      (error: Error) => settle({ error: error.message }),
    );
    return () => controller.abort();
  }, [path, attempt]);

  const reload = useCallback(() => setAttempt((n) => n + 1), []);
  // A result for another path is out of date. One for an earlier attempt stays
  // on screen while its replacement loads.
  const current = result?.path === path ? result : null;
  return {
    data: current?.data,
    error: current?.error,
    loading: current === null || current.attempt !== attempt,
    reload,
  };
}
