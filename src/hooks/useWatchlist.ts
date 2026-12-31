import { useCallback, useEffect, useState } from 'react';

const STORAGE_KEY = 'etf-flow-watchlist-v1';
const DEFAULT_WATCHLIST = ['510300', '159915', '588000', '510050'];

export function useWatchlist() {
  const [watchlist, setWatchlist] = useState<string[]>(() => {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) {
          return parsed.filter((c): c is string => typeof c === 'string');
        }
      }
    } catch {
      // ignore storage errors
    }
    return DEFAULT_WATCHLIST;
  });

  useEffect(() => {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(watchlist));
    } catch {
      // ignore storage errors
    }
  }, [watchlist]);

  const toggleWatch = useCallback((code: string) => {
    setWatchlist((prev) =>
      prev.includes(code) ? prev.filter((c) => c !== code) : [code, ...prev],
    );
  }, []);

  const isWatched = useCallback(
    (code: string) => watchlist.includes(code),
    [watchlist],
  );

  return { watchlist, toggleWatch, isWatched };
}
