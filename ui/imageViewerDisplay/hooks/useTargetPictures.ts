/**
 * @file useTargetPictures.ts
 * @description Lists a target's stretched FITS pictures for the Image Viewer, newest first. A target can
 * have several stacks for each camera and telescope setup, and each stack can have a black and white and
 * a color picture. The viewer opens on the newest and lets the user switch to the others.
 */

import { useEffect, useState, useSyncExternalStore } from 'react';
import { fetchTargetPictures } from '../../common/services/imaging/imageService';
import type { TargetPicture } from '../../common/types/backendTypes';
import { getTargetImageCacheVersion, subscribeToTargetImageCache } from './targetImageCache';

/** Result of the useTargetPictures hook. */
export interface UseTargetPicturesResult {
    /** The target's pictures, newest first. Empty until they are read, and when the target has none. */
    pictures: TargetPicture[];
    /** True once the list for this target was read (it may be empty). */
    loaded: boolean;
}

/**
 * Reads the list of a target's pictures. It is read again when the library changed.
 *
 * @param targetId The target shown in the viewer, or an empty value for none.
 * @returns The pictures and whether they were read.
 */
export function useTargetPictures(targetId: string | null | undefined): UseTargetPicturesResult {
    const [found, setFound] = useState<{ targetId: string; pictures: TargetPicture[] } | null>(null);
    // Goes up when the library changed, so the list is read again.
    const cacheVersion = useSyncExternalStore(subscribeToTargetImageCache, getTargetImageCacheVersion);

    useEffect(() => {
        if (!targetId) return undefined;
        const controller = new AbortController();
        fetchTargetPictures(targetId, controller.signal)
            .then((pictures) => {
                if (!controller.signal.aborted) setFound({ targetId, pictures });
            })
            .catch(() => {
                // A list that cannot be read is shown as no pictures; the request itself is not an error to show.
                if (!controller.signal.aborted) setFound({ targetId, pictures: [] });
            });
        return () => controller.abort();
    }, [targetId, cacheVersion]);

    // A list read for another target is never shown for this one.
    return found && found.targetId === targetId
        ? { pictures: found.pictures, loaded: true }
        : { pictures: [], loaded: false };
}
