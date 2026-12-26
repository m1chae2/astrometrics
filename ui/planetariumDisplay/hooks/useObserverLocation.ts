/**
 * @module useObserverLocation
 * @fileoverview React hook for fetching the telescope observer's geographic position.
 *
 * The backend answers with the site it knows, or null. No site is ever made up here: not while the
 * answer is on its way, and not when the request fails.
 */

import { useEffect, useState } from 'react';
import { useBackendFetch } from '../../common/hooks/useBackendFetch';
import { callBackend } from '../../common/services/backendApi';
import { ObserverLocation } from '../../common/types/planetariumTypes';

/**
 * Fetches the observer's site from the backend.
 *
 * @func useObserverLocation
 * @returns {{ location: ObserverLocation | null; loading: boolean }}
 *   location — The observer's coordinates, or null when no site is known.
 *   loading — True while the request is in flight.
 */
export const useObserverLocation = () => {
  // Saving the settings may move the observatory, so the site is read again.
  const [reads, setReads] = useState(0);
  useEffect(() => {
    const readAgain = () => setReads((count) => count + 1);
    window.addEventListener('astrometrics:configChange', readAgain);
    return () => window.removeEventListener('astrometrics:configChange', readAgain);
  }, []);
  const { data, loading } = useBackendFetch<ObserverLocation | null>(
    async (signal) => {
      try {
        return await callBackend('planetarium:get_observer_location', {}, { signal, silent: true });
      } catch (err: unknown) {
        if (err instanceof Error && err.name === 'AbortError') {
          throw err;
        }
        // A site that cannot be read is the same as no site.
        return null;
      }
    },
    [reads]
  );

  // Only the first read counts as loading: a later one keeps the sky on screen.
  return { location: data ?? null, loading: loading && reads === 0 };
};
