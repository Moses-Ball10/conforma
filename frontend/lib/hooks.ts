"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export function usePolling<T>(
  fetcher: () => Promise<T>,
  deps: unknown[],
  interval: (data: T | undefined) => number | null,
) {
  const [data, setData] = useState<T | undefined>(undefined);
  const [error, setError] = useState<Error | null>(null);
  const [loading, setLoading] = useState(true);
  const fetcherRef = useRef(fetcher);
  const intervalRef = useRef(interval);
  fetcherRef.current = fetcher;
  intervalRef.current = interval;
  const tick = useRef(0);

  const refresh = useCallback(async () => {
    const id = ++tick.current;
    try {
      const d = await fetcherRef.current();
      if (id === tick.current) {
        setData(d);
        setError(null);
      }
      return d;
    } catch (e) {
      if (id === tick.current) setError(e as Error);
      return undefined;
    } finally {
      if (id === tick.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let cancelled = false;
    setLoading(true);
    const loop = async () => {
      const d = await refresh();
      if (cancelled) return;
      const ms = intervalRef.current(d);
      if (ms) timer = setTimeout(loop, ms);
    };
    loop();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  return { data, error, loading, refresh, setData };
}

export function useDebouncedCallback<A extends unknown[]>(fn: (...args: A) => void, delay: number) {
  const fnRef = useRef(fn);
  fnRef.current = fn;
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current);
  }, []);
  return useCallback(
    (...args: A) => {
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => fnRef.current(...args), delay);
    },
    [delay],
  );
}
