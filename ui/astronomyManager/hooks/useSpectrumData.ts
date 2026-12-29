import { useState, useRef, useEffect, useCallback } from 'react';
import { fetchAstronomyData } from '../../common/services/astronomyService';
import { reportError } from '../../common/utils/reportError';
import { on as onEvent } from '../../common/utils/eventBus';
import { getTargetsUpdatedVersion } from '../../common/utils/targetsUpdatedVersion';

import { Spectrum, StarPhotometryTransfer } from '../../common/types/backendTypes';

/** Represents parsed astronomy data, extending the base Spectrum with processed arrays. */
export interface ParsedAstronomyData extends Spectrum {
    /** Array of wavelength values in Angstroms. */
    wavelength: number[];
    /** Array of intensity/flux values for the spectrum. */
    spectrumFlux: number[];
}

/** Result of the useSpectrumData hook. */
export interface UseSpectrumDataResult {
    /** The parsed astronomy data, or null if not loaded. */
    astronomyData: ParsedAstronomyData | null;
    /** Whether the data is currently loading. */
    loading: boolean;
    /** Error message if fetching or parsing failed. */
    error: string | null;
    /** Replaces the loaded star, and its cached copy, with a newer version from the backend. */
    replaceAstronomyData: (updatedStar: Spectrum) => void;
}

/**
 * Turns a star record from the backend into the parsed form the display uses.
 * @param star The star record as the backend sent it.
 * @return The record with its plot arrays copied to `wavelength` and `spectrumFlux`.
 */
function parseStar(star: Spectrum): ParsedAstronomyData {
    const plotData = star.plot_data || { wavelengths: [], intensities: [] };
    return { ...star, wavelength: plotData.wavelengths, spectrumFlux: plotData.intensities };
}

/**
 * Custom hook to fetch and parse astronomy data.
 *
 * When the library reports that a target changed (`targetsUpdated`, which the app also sends
 * when an analysis job ends, wherever it was started), the shown star is read again in the
 * background if it belongs to that target. The star stays on screen until the new record
 * arrives, so the person's selection, tab and scroll do not change. A display that was hidden
 * (paused) while an update happened reads the shown star again once, when it runs again.
 * @param pendingId The ID of the object to load.
 * @param onLoaded Optional callback triggered when loading is complete.
 */
export function useSpectrumData(
    pendingId: string,
    onLoaded?: (id: string) => void
): UseSpectrumDataResult {
    const [astronomyData, setAstronomyData] = useState<ParsedAstronomyData | null>(null);
    const [loading, setLoading] = useState<boolean>(false);
    const [error, setError] = useState<string | null>(null);

    const cacheRef = useRef<Map<string, ParsedAstronomyData>>(new Map());
    const onLoadedRef = useRef(onLoaded);
    // The id the currently shown star was requested under. `pendingId` is
    // cleared once a star loads, so this is what its cached copy is keyed by.
    const loadedKeyRef = useRef<string>('');

    // The shown star, and the count of target updates already handled.
    const shownStarRef = useRef<ParsedAstronomyData | null>(null);
    const seenVersionRef = useRef<number>(getTargetsUpdatedVersion());
    const refreshControllerRef = useRef<AbortController | null>(null);

    useEffect(() => {
        onLoadedRef.current = onLoaded;
    }, [onLoaded]);

    useEffect(() => {
        shownStarRef.current = astronomyData;
    }, [astronomyData]);

    useEffect(() => {
        if (!pendingId) return;

        let cancelled = false;
        const controller = new AbortController();

        // Check cache for existing data.
        const cached = cacheRef.current.get(pendingId);
        if (cached) {
            loadedKeyRef.current = pendingId;
            setAstronomyData(cached);
            onLoadedRef.current?.(pendingId);
            return;
        }

        setLoading(true);
        setError(null);
        setAstronomyData(null);

        (async () => {
            try {
                const fetched = (await fetchAstronomyData(pendingId, controller.signal)) as Spectrum | null;
                if (cancelled || !fetched) return;

                // Use canonical plotData from backend to eliminate client-side guessing
                const result = parseStar(fetched);

                cacheRef.current.set(pendingId, result);
                if (!cancelled) {
                    loadedKeyRef.current = pendingId;
                    setAstronomyData(result);
                    onLoadedRef.current?.(pendingId);
                }
            } catch (err: unknown) {
                if (!cancelled) {
                    const msg = err instanceof Error ? err.message : String(err);
                    setError(msg || 'Failed to fetch astronomy data');
                    // Always report errors from this hook so they can be surfaced via the global handler.
                    reportError(err instanceof Error ? err : new Error(msg), 'astronomy-hook');
                }
            } finally {
                if (!cancelled) setLoading(false);
            }
        })();

        return () => {
            cancelled = true;
            controller.abort();
        };
    }, [pendingId]);

    // Declared after the load effect above, so when a paused display runs again that effect
    // reads the cache first and this one then clears it and reads the shown star again.
    // Read the shown star again in the background after its target changed.
    useEffect(() => {
        /** Reads the shown star again and swaps it in when it arrives. */
        const refreshShownStar = (): void => {
            const key = loadedKeyRef.current;
            if (!key || !shownStarRef.current) return;
            refreshControllerRef.current?.abort();
            const controller = new AbortController();
            refreshControllerRef.current = controller;
            void (async () => {
                try {
                    const fetched = (await fetchAstronomyData(key, controller.signal)) as Spectrum | null;
                    if (controller.signal.aborted || !fetched || loadedKeyRef.current !== key) return;
                    const replacement = parseStar(fetched);
                    cacheRef.current.set(key, replacement);
                    setAstronomyData(replacement);
                } catch (err: unknown) {
                    if (controller.signal.aborted) return;
                    const msg = err instanceof Error ? err.message : String(err);
                    reportError(err instanceof Error ? err : new Error(msg), 'astronomy-hook');
                }
            })();
        };

        // Updates that came while this display was paused: its cached stars may be old.
        const currentVersion = getTargetsUpdatedVersion();
        if (seenVersionRef.current !== currentVersion) {
            seenVersionRef.current = currentVersion;
            cacheRef.current.clear();
            refreshShownStar();
        }

        const detach = onEvent('targetsUpdated', (payload) => {
            seenVersionRef.current = getTargetsUpdatedVersion();
            const updatedTarget = (payload as { id?: string } | undefined)?.id;
            const belongsToTarget = (star: ParsedAstronomyData): boolean =>
                !updatedTarget || (Array.isArray(star.target_ids) && star.target_ids.includes(updatedTarget));
            // Other cached stars of that target are old too: drop them so they load fresh when opened.
            for (const [key, star] of cacheRef.current) {
                if (belongsToTarget(star)) cacheRef.current.delete(key);
            }
            const shown = shownStarRef.current;
            if (shown && belongsToTarget(shown)) refreshShownStar();
        });

        return () => {
            detach();
            refreshControllerRef.current?.abort();
        };
    }, []);

    const replaceAstronomyData = useCallback((updatedStar: Spectrum) => {
        const plotData = updatedStar.plot_data || { wavelengths: [], intensities: [] };
        const replacement: ParsedAstronomyData = {
            ...updatedStar,
            wavelength: plotData.wavelengths,
            spectrumFlux: plotData.intensities,
        };
        if (loadedKeyRef.current) cacheRef.current.set(loadedKeyRef.current, replacement);
        setAstronomyData(replacement);
    }, []);

    return { astronomyData, loading, error, replaceAstronomyData };
}
