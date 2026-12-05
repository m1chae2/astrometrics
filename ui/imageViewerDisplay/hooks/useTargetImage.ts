import { useState, useRef, useEffect, useSyncExternalStore } from 'react';
import { fetchPicture } from '../../common/services/imaging/imageService';
import {
    cacheTargetImage,
    cacheTargetPreview,
    getCachedTargetPreview,
    getCachedTargetImage,
    getTargetImageCacheVersion,
    setShownTargetImage,
    subscribeToTargetImageCache,
} from './targetImageCache';

/** Result of the useTargetImage hook. */
export interface UseTargetImageResult {
    /** Object URL of the picture. */
    imageUrl: string | null;
    /** Raw Blob of the picture data. */
    imageBlob: Blob | null;
    /**
     * Small JPEG preview of a stretched FITS picture, available before the picture itself (at once when kept from an earlier visit or a prefetch).
     * Null when there is none. It stays until the picture changes; the viewer stops drawing it once the picture is ready.
     */
    previewBlob: Blob | null;
    /** Whether the image is currently being fetched. */
    loading: boolean;
    /** Error message if image fetching failed. */
    error: string | null;
}

/**
 * Custom hook to fetch and cache one stretched FITS picture of a target.
 *
 * While another picture of the same target is being read, the picture on screen stays, so the
 * viewer keeps its zoom and position when the new picture has the same size.
 *
 * @param targetId The ID of the target to load an image for.
 * @param picturePath The FITS picture to show, or null when the target has none (or its list is not read yet).
 * @param picturesLoaded Whether the target's list of pictures was read, so a null path means "no picture".
 * @param onImageLoaded Optional callback triggered when the image is successfully loaded.
 */
export function useTargetImage(
    targetId: string,
    picturePath: string | null,
    picturesLoaded: boolean,
    onImageLoaded?: (target: string) => void
): UseTargetImageResult {
    const [imageUrl, setImageUrl] = useState<string | null>(null);
    const [imageBlob, setImageBlob] = useState<Blob | null>(null);
    const [previewBlob, setPreviewBlob] = useState<Blob | null>(null);
    // Seeded from whether a target is already selected at mount (e.g.
    // restored from localStorage) rather than always starting false. The app
    // boot readiness check (see ImageViewerDisplay.tsx, ui/common/utils/
    // appBootReadiness.ts) gates the splash screen on `!loading`; if this
    // started false unconditionally, that check would read "ready" on the
    // very first render, before the fetch effect below even runs, and the
    // splash would dismiss before the real image fetch (which can take
    // several seconds) has started.
    const [loading, setLoading] = useState<boolean>(() => Boolean(targetId));
    const [error, setError] = useState<string | null>(null);

    const fetchController = useRef<AbortController | null>(null);
    // The target and cache version the picture on screen belongs to. A picture of the same target and
    // version stays on screen while another one is read; anything else is cleared first.
    const shownFor = useRef<{ targetId: string; version: number } | null>(null);
    // The pictures are kept outside this component (see targetImageCache.ts),
    // so they survive the display being paused while hidden. The version goes
    // up when the library changed and the pictures must be read again.
    const cacheVersion = useSyncExternalStore(subscribeToTargetImageCache, getTargetImageCacheVersion);

    const onLoadedRef = useRef(onImageLoaded);
    useEffect(() => {
        onLoadedRef.current = onImageLoaded;
    }, [onImageLoaded]);

    // Fetch the image whenever the target or the chosen picture changes or the cache is invalidated.
    useEffect(() => {
        if (!targetId) return;

        // The picture of this target is in use: the cache must not free it.
        setShownTargetImage(picturePath);

        // Abort any outstanding fetch.
        try {
            fetchController.current?.abort();
        } catch {
            // Ignore.
        }
        const controller = new AbortController();
        fetchController.current = controller;

        const previous = shownFor.current;
        if (!previous || previous.targetId !== targetId || previous.version !== cacheVersion) {
            setImageUrl(null);
            setImageBlob(null);
        }
        shownFor.current = { targetId, version: cacheVersion };

        setError(null);
        if (!picturesLoaded) {
            // The list of pictures is still being read.
            setPreviewBlob(null);
            setLoading(true);
            return;
        }
        if (!picturePath) {
            // No FITS picture for this target (a status, not an error): the viewer says so.
            setImageUrl(null);
            setImageBlob(null);
            setPreviewBlob(null);
            setLoading(false);
            onLoadedRef.current?.(targetId);
            return;
        }

        setLoading(true);
        // A kept preview is shown at once, whether or not the full picture is kept.
        setPreviewBlob(getCachedTargetPreview(picturePath) ?? null);

        // Prefer session cache if available.
        const cached = getCachedTargetImage(picturePath);
        if (cached && cached.objectUrl) {
            setImageUrl(cached.objectUrl);
            setImageBlob(cached.blob);
            setLoading(false);
            onLoadedRef.current?.(targetId);
            return;
        }

        // The preview stays until the picture changes; the viewer stops drawing it once the full picture is ready.
        fetchPicture(picturePath, controller.signal, (preview) => {
            cacheTargetPreview(picturePath, preview);
            if (!controller.signal.aborted) setPreviewBlob(preview);
        })
            .then((blob) => {
                if (!blob) {
                    // The picture file is gone (a status, not an error): the viewer says so.
                    // The small preview goes too, because it is only a placeholder for the FITS.
                    if (!controller.signal.aborted) {
                        setImageUrl(null);
                        setImageBlob(null);
                        setPreviewBlob(null);
                    }
                    onLoadedRef.current?.(targetId);
                    return;
                }
                if (!controller.signal.aborted) {
                    const url = cacheTargetImage(picturePath, blob).objectUrl;
                    setImageUrl(url);
                    setImageBlob(blob);
                    onLoadedRef.current?.(targetId);
                }
            })
            .catch((err: unknown) => {
                if (err instanceof Error && err.name === 'AbortError') return;
                // Error already reported by backendApi
                setError('Failed to fetch processed image.');
            })
            .finally(() => {
                if (!controller.signal.aborted) {
                    setLoading(false);
                }
                if (fetchController.current === controller) {
                    fetchController.current = null;
                }
            });

        return () => {
            try {
                controller.abort();
            } catch {
                // Ignore.
            }
        };
    }, [targetId, picturePath, picturesLoaded, cacheVersion]);

    return { imageUrl, imageBlob, previewBlob, loading, error };
}
