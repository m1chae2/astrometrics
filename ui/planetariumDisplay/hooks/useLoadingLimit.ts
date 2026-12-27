/**
 * @file useLoadingLimit.ts
 * @description Limits how long a loading bar stands: true for a while after an object is picked, then
 * false, so the card never keeps a bar for an answer that is very slow or never comes.
 */
import { useEffect, useState } from 'react';

/** How long a loading bar is shown at most. */
export const LOADING_LIMIT_MS = 8000;

/**
 * Says whether a loading bar may still be shown.
 * @param key What is being loaded; a new one starts the time again.
 * @return True until the limit has passed.
 */
export function useLoadingLimit(key: string): boolean {
  const [expiredKey, setExpiredKey] = useState<string | null>(null);
  useEffect(() => {
    setExpiredKey(null);
    const timer = window.setTimeout(() => setExpiredKey(key), LOADING_LIMIT_MS);
    return () => window.clearTimeout(timer);
  }, [key]);
  return expiredKey !== key;
}
