/**
 * @file useColorPreview.ts
 * @description Finds and loads a target's color picture for the Image Viewer.
 *
 * Some black-and-white stacks get a color picture made from the colors of
 * another stack of the same target, saved as a FITS file. The target record
 * names that picture (`stacking.colorPreviewImage`). This hook reads the name,
 * and loads the FITS file only when the user asks to see it in color. A file
 * that is not on disk is reported as no color picture, so the Color choice is
 * not offered. The hook never shows a JPEG.
 */

import { useEffect, useState, useSyncExternalStore } from 'react';
import { fetchColorPreviewPath, fetchColorPreviewPicture } from '../../common/services/imaging/imageService';
import {
    cacheColorPicture,
    getCachedColorPicture,
    getTargetImageCacheVersion,
    setShownColorPicture,
    subscribeToTargetImageCache,
} from './targetImageCache';

/** Result of the useColorPreview hook. */
export interface UseColorPreviewResult {
    /** Path of the target's color FITS file, or null when it has none or the file is missing. */
    colorPreviewPath: string | null;
    /** Object URL of the color picture, once loaded and while color is chosen. */
    imageUrl: string | null;
    /** The color picture, once loaded and while color is chosen. */
    imageBlob: Blob | null;
    /** True while the color picture is being read. */
    loading: boolean;
    /** Error text when the color picture could not be read. */
    error: string | null;
}

/**
 * Finds a target's color picture and loads it while color is chosen.
 *
 * @param targetId The target shown in the viewer.
 * @param showColor True when the user chose the color picture.
 * @returns The picture's path and, while color is chosen, the loaded picture.
 */
export function useColorPreview(targetId: string, showColor: boolean): UseColorPreviewResult {
    const [recordedPath, setRecordedPath] = useState<string | null>(null);
    // The recorded path whose file turned out to be missing.
    const [missingPath, setMissingPath] = useState<string | null>(null);
    const colorPreviewPath = recordedPath !== null && recordedPath !== missingPath ? recordedPath : null;
    // Goes up when a picture was read and kept, so the picture is drawn.
    const [loadedCount, setLoadedCount] = useState(0);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState<string | null>(null);
    // Goes up when the library changed, so the record is read again.
    const cacheVersion = useSyncExternalStore(subscribeToTargetImageCache, getTargetImageCacheVersion);

    // Read the name of the color picture from the target record.
    useEffect(() => {
        setRecordedPath(null);
        setMissingPath(null);
        if (!targetId) return;
        const controller = new AbortController();
        fetchColorPreviewPath(targetId, controller.signal)
            .then((path) => {
                if (!controller.signal.aborted) setRecordedPath(path);
            })
            .catch(() => {
                // No record means no color picture; the switch stays hidden.
            });
        return () => controller.abort();
    }, [targetId, cacheVersion]);

    // Load the color picture only while color is chosen.
    const wanted = showColor ? colorPreviewPath : null;
    useEffect(() => {
        setShownColorPicture(wanted);
        setError(null);
        if (!wanted || getCachedColorPicture(wanted)) {
            setLoading(false);
            return;
        }
        const controller = new AbortController();
        setLoading(true);
        fetchColorPreviewPicture(wanted, controller.signal)
            .then((blob) => {
                if (controller.signal.aborted) return;
                if (!blob) {
                    // No color FITS file: that is a status, so the Color choice goes away.
                    setMissingPath(wanted);
                    return;
                }
                cacheColorPicture(wanted, blob);
                // Draw again: the picture is read from the cache below.
                setLoadedCount((count) => count + 1);
            })
            .catch((err: unknown) => {
                if (err instanceof Error && err.name === 'AbortError') return;
                if (!controller.signal.aborted) setError('Could not show the color picture.');
            })
            .finally(() => {
                if (!controller.signal.aborted) setLoading(false);
            });
        // The object URL is kept in the cache, not freed here: a paused viewer runs this cleanup too.
        return () => controller.abort();
    }, [wanted, cacheVersion]);

    // Read the picture from the cache while drawing, not in an effect. A switch back to a picture
    // that is kept then never draws one empty frame, which would take the viewer apart and lose
    // the zoom and position.
    void loadedCount;
    const entry = wanted ? getCachedColorPicture(wanted) : undefined;
    const imageUrl = entry?.objectUrl ?? null;
    const imageBlob = entry?.blob ?? null;

    return { colorPreviewPath, imageUrl, imageBlob, loading, error };
}
