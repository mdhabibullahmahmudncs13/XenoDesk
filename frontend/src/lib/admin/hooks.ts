"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AdminApiError, adminGet } from "./api";

/**
 * A data-loading hook with the three states every screen needs.
 *
 * The error is kept as the API's own wording rather than a generic string,
 * because the API's messages say what was wrong *and* what was wanted — "This
 * action requires re-authentication" is more useful to an operator than
 * "Request failed".
 */
export function useAdminQuery<T>(
  path: string | null,
  deps: readonly unknown[] = [],
): {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
} {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(Boolean(path));
  const [nonce, setNonce] = useState(0);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    if (!path) {
      setData(null);
      setError(null);
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    adminGet<T>(path, { signal: controller.signal })
      .then((result) => {
        if (!mounted.current || controller.signal.aborted) return;
        setData(result);
      })
      .catch((reason: unknown) => {
        if (!mounted.current || controller.signal.aborted) return;
        setError(reason instanceof Error ? reason.message : "Request failed.");
      })
      .finally(() => {
        if (!mounted.current || controller.signal.aborted) return;
        setLoading(false);
      });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, nonce, ...deps]);

  const reload = useCallback(() => setNonce((value) => value + 1), []);
  return { data, error, loading, reload };
}

/** A mutation hook: it runs the call and holds the outcome. */
export function useAdminAction<TArgs extends unknown[], TResult>(
  action: (...args: TArgs) => Promise<TResult>,
): {
  run: (...args: TArgs) => Promise<TResult | null>;
  busy: boolean;
  error: string | null;
  clearError: () => void;
} {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const run = useCallback(
    async (...args: TArgs) => {
      setBusy(true);
      setError(null);
      try {
        const result = await action(...args);
        return result;
      } catch (reason) {
        const message =
          reason instanceof AdminApiError
            ? reason.message
            : reason instanceof Error
              ? reason.message
              : "The action failed.";
        if (mounted.current) setError(message);
        return null;
      } finally {
        if (mounted.current) setBusy(false);
      }
    },
    [action],
  );

  return { run, busy, error, clearError: useCallback(() => setError(null), []) };
}

/** A debounced value, for search boxes that hit the API as you type. */
export function useDebounced<T>(value: T, delay = 300): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}
