"use client";

import { apiRequest, messageForError } from "@/lib/api-client";
import { useCallback, useEffect, useState } from "react";

export function useApiResource<T>(path: string | null) {
  const [snapshot, setSnapshot] = useState<{ path: string; data: T | null; loading: boolean; error: string } | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    if (!path) return;
    let cancelled = false;
    apiRequest<T>(path)
      .then((value) => {
        if (!cancelled) setSnapshot({ path, data: value, loading: false, error: "" });
      })
      .catch((cause: unknown) => {
        if (!cancelled) setSnapshot({ path, data: null, loading: false, error: messageForError(cause) });
      });
    return () => {
      cancelled = true;
    };
  }, [path, refreshKey]);

  const reload = useCallback(() => setRefreshKey((current) => current + 1), []);
  const matches = snapshot?.path === path;
  return {
    data: matches ? snapshot.data : null,
    loading: Boolean(path) && (!matches || snapshot.loading),
    error: matches ? snapshot.error : "",
    reload,
  };
}
