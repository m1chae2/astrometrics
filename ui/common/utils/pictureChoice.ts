/**
 * @file pictureChoice.ts
 * @description Chooses which of a target's pictures the Image Viewer opens on. The backend lists the
 * pictures newest first and marks each one made from a stack of the default observatory configuration.
 * The viewer opens on the newest picture of the default configuration, else on the newest picture of all.
 */
import type { TargetPicture } from '../types/backendTypes';

/**
 * Picks the picture to open on.
 *
 * @param pictures The target's pictures, newest first, as `images:list_pictures` gives them.
 * @returns The first picture made from a stack of the default configuration, else the first picture,
 *   or null when the target has none.
 */
export function chooseDefaultPicture<T extends Pick<TargetPicture, 'is_default_configuration'>>(
    pictures: readonly T[],
): T | null {
    return pictures.find((picture) => picture.is_default_configuration) ?? pictures[0] ?? null;
}
