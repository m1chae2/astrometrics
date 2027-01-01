/**
 * @fileoverview Pure filtering, sorting and labelling rules for the shared
 * target list. Kept free of React so each rule can be unit tested directly.
 */

import type { TargetCameraIndex } from '../services/backendApi';
import { TargetObjectType } from '../types/backendTypes';

/** The catalog choices every target list offers. */
export const CATALOG_ALL = 'All Targets';
export const CATALOG_MESSIER = 'Messier Catalog';
export const CATALOG_NGC_IC = 'NGC IC Catalog';
export const CATALOG_NO_IMAGE = 'No Image';
export const CATALOG_STARS = 'Stars';
export const CATALOG_PLANETS = 'Planets';

/** Shown in the camera tab to mean "do not filter by camera". */
export const CAMERA_ALL = 'All Cameras';

export const SORT_ALPHABETICAL = 'A–Z';
export const SORT_NEWEST = 'Newest';

export type SortChoice = typeof SORT_ALPHABETICAL | typeof SORT_NEWEST;

/** The slice of one stack of a target that the list rules read. */
export interface StackListEntry {
    /** The stacked FITS file. */
    stacked_image?: string;
    /** When the stack was made, or null when it is not known. */
    created_at?: string | null;
}

/** The slice of a target the list rules read. */
export interface TargetListEntry {
    id?: string;
    name?: string;
    /** The kind of sky object, read from the name by the library (`Target.object_type`). */
    object_type?: TargetObjectType | `${TargetObjectType}`;
    /** Every stack of the target (images and spectra); each names its stacked file. */
    stacks?: ReadonlyArray<StackListEntry>;
}

/**
 * Normalizes a target name for matching: non-breaking spaces and underscores
 * become plain spaces.
 *
 * @param {string} rawName - The name or id as stored.
 * @return {string} The cleaned name.
 */
export const cleanTargetName = (rawName: string): string =>
    rawName.replace(/\u00A0/g, ' ').replace(/_/g, ' ').trim();

/**
 * Finds the id the list uses for a target.
 *
 * @param {TargetListEntry} target - The target.
 * @return {string} Its id, falling back to its name.
 */
export const targetListId = (target: TargetListEntry): string =>
    String(target.id || target.name || '');

/**
 * Tells whether a target is in the library's target list, that is, whether it has frames on this
 * computer. Spaces, underscores and letter case are ignored, so "M_81" matches "m 81".
 *
 * @param {readonly (TargetListEntry | string)[]} targets - The target list.
 * @param {string} targetId - The target to look for.
 * @return {boolean} True when the target is in the list.
 */
export const isTargetInList = (targets: readonly (TargetListEntry | string)[], targetId: string): boolean => {
    if (!targetId) return false;
    const normalize = (name: string) => name.replace(/[_\s]/g, '').toLowerCase();
    const wanted = normalize(targetId);
    return targets.some((target) => normalize(typeof target === 'string' ? target : targetListId(target)) === wanted);
};

/**
 * Tells whether a target has a stack.
 *
 * @param {TargetListEntry} target - The target.
 * @return {boolean} True when at least one of its stacks names a stacked file.
 */
export const hasProcessedImage = (target: TargetListEntry): boolean =>
    (target.stacks ?? []).some(
        (stack) => typeof stack.stacked_image === 'string' && stack.stacked_image.trim() !== '',
    );

/**
 * Finds the newest stack: the one that was made last. A stack with no known time
 * is the oldest, and of two equally old stacks the one listed first wins. The
 * target list's quality badge and any other "the target's stack" read use this stack.
 *
 * @param {ReadonlyArray<T>} stacks - The stacks of a target.
 * @return {T | null} The newest stack that names a stacked file, or null when there is none.
 */
export const newestStack = <T extends StackListEntry>(stacks: ReadonlyArray<T> | undefined): T | null => {
    let newest: T | null = null;
    let newestTime = Number.NEGATIVE_INFINITY;
    for (const stack of stacks ?? []) {
        if (!stack.stacked_image || stack.stacked_image.trim() === '') continue;
        const parsed = Date.parse(stack.created_at ?? '');
        const time = Number.isNaN(parsed) ? Number.NEGATIVE_INFINITY : parsed;
        if (newest === null || time > newestTime) {
            newest = stack;
            newestTime = time;
        }
    }
    return newest;
};

/** The library's object kinds each name-based catalog choice shows. */
const CATALOG_OBJECT_TYPES: Record<string, ReadonlyArray<string>> = {
    [CATALOG_PLANETS]: [TargetObjectType.SOLAR_SYSTEM],
    [CATALOG_STARS]: [TargetObjectType.STAR],
    [CATALOG_MESSIER]: [TargetObjectType.MESSIER],
    [CATALOG_NGC_IC]: [TargetObjectType.NGC, TargetObjectType.IC],
};

/**
 * Tells whether a target belongs to the chosen catalog.
 *
 * Targets without a processed image are hidden in every catalog except
 * "No Image", which shows only those. The other catalogs go by the
 * target's `objectType`, which the library reads from the name.
 *
 * @param {TargetListEntry} target - The target.
 * @param {string} catalog - One of the CATALOG_* choices.
 * @return {boolean} True when the target should be listed.
 */
export const matchesCatalog = (target: TargetListEntry, catalog: string): boolean => {
    const isProcessed = hasProcessedImage(target);
    if (catalog === CATALOG_NO_IMAGE) return !isProcessed;
    if (!isProcessed) return false;
    const kinds = CATALOG_OBJECT_TYPES[catalog];
    return kinds === undefined || kinds.includes(String(target.object_type ?? ''));
};

/**
 * Tells whether a target has light frames from the chosen camera.
 *
 * @param {TargetListEntry} target - The target.
 * @param {string} camera - A configured camera name, or CAMERA_ALL.
 * @param {TargetCameraIndex | undefined} cameraIndex - The backend's camera summary.
 * @return {boolean} True when the target should be listed.
 */
export const matchesCamera = (
    target: TargetListEntry,
    camera: string,
    cameraIndex: TargetCameraIndex | undefined
): boolean => {
    if (camera === CAMERA_ALL) return true;
    const targetEntry = cameraIndex?.targets[targetListId(target)];
    return !!targetEntry?.cameras[camera];
};

/**
 * Finds when a target was last imaged, for the chosen camera if one is set.
 *
 * @param {TargetListEntry} target - The target.
 * @param {string} camera - A configured camera name, or CAMERA_ALL.
 * @param {TargetCameraIndex | undefined} cameraIndex - The backend's camera summary.
 * @return {number | null} Seconds since 1970, or null when unknown.
 */
export const lastImagedTime = (
    target: TargetListEntry,
    camera: string,
    cameraIndex: TargetCameraIndex | undefined
): number | null => {
    const targetEntry = cameraIndex?.targets[targetListId(target)];
    if (!targetEntry) return null;
    if (camera === CAMERA_ALL) return targetEntry.last_frame_time;
    return targetEntry.cameras[camera]?.last_frame_time ?? null;
};

/**
 * Compares two names so that numbers sort as numbers (M 2 before M 10).
 *
 * @param {string} first - First name.
 * @param {string} second - Second name.
 * @return {number} Negative, zero or positive, as for Array.sort.
 */
export const compareNamesNaturally = (first: string, second: string): number =>
    cleanTargetName(first).localeCompare(cleanTargetName(second), undefined, {
        numeric: true,
        sensitivity: 'base',
    });

/**
 * Sorts targets by name or by how recently they were imaged.
 *
 * Under "Newest", targets with no known time go last, ordered by name.
 *
 * @param {T[]} targets - The targets to sort.
 * @param {SortChoice} sort - SORT_ALPHABETICAL or SORT_NEWEST.
 * @param {string} camera - The chosen camera, used for the "Newest" time.
 * @param {TargetCameraIndex | undefined} cameraIndex - The backend's camera summary.
 * @return {T[]} A new sorted array.
 */
export const sortTargets = <T extends TargetListEntry>(
    targets: T[],
    sort: SortChoice,
    camera: string,
    cameraIndex: TargetCameraIndex | undefined
): T[] => {
    const byName = (first: T, second: T) =>
        compareNamesNaturally(targetListId(first), targetListId(second));
    if (sort === SORT_ALPHABETICAL) return [...targets].sort(byName);
    return [...targets].sort((first, second) => {
        const firstTime = lastImagedTime(first, camera, cameraIndex);
        const secondTime = lastImagedTime(second, camera, cameraIndex);
        if (firstTime === null && secondTime === null) return byName(first, second);
        if (firstTime === null) return 1;
        if (secondTime === null) return -1;
        return secondTime - firstTime || byName(first, second);
    });
};

/**
 * Formats a last-imaged time for a list row's subtitle, as the date on this
 * computer's clock. A picture taken in the evening keeps that evening's date.
 *
 * @param {number | null} timestampSeconds - Seconds since 1970, or null.
 * @return {string | undefined} A short label such as "Imaged 2026-10-02", or undefined.
 */
export const formatLastImaged = (timestampSeconds: number | null): string | undefined => {
    if (timestampSeconds === null) return undefined;
    const moment = new Date(timestampSeconds * 1000);
    const month = String(moment.getMonth() + 1).padStart(2, '0');
    const day = String(moment.getDate()).padStart(2, '0');
    return `Imaged ${moment.getFullYear()}-${month}-${day}`;
};

/**
 * Picks the target every display should show when the user has not chosen one.
 *
 * Only targets with a processed or stacked image qualify, so a display never
 * opens on a target that has nothing to draw. Among those, the one imaged most
 * recently wins; targets with no known imaging time come last, in list order.
 * When no target has an image, the first target is returned so the lists still
 * have a selection.
 *
 * @param {TargetListEntry[]} targets - Every target the library lists.
 * @param {TargetCameraIndex | undefined} cameraIndex - The backend's camera summary.
 * @return {string | null} The chosen target id, or null when there are no targets.
 */
export const pickDefaultTargetId = (
    targets: ReadonlyArray<TargetListEntry | string>,
    cameraIndex: TargetCameraIndex | undefined
): string | null => {
    const entries = targets.filter((target): target is TargetListEntry => typeof target !== 'string');
    let best: TargetListEntry | null = null;
    let bestTime = -Infinity;
    for (const target of entries) {
        if (!hasProcessedImage(target)) continue;
        const imagedAt = lastImagedTime(target, CAMERA_ALL, cameraIndex) ?? -Infinity;
        if (best === null || imagedAt > bestTime) {
            best = target;
            bestTime = imagedAt;
        }
    }
    if (best) return targetListId(best) || null;
    const first = targets[0];
    if (first === undefined) return null;
    return (typeof first === 'string' ? first : targetListId(first)) || null;
};

/** The target counts shown beside the filter choices of the target list. */
export interface TargetChoiceCounts {
    /** How many targets each catalog choice would list, given the camera choice and the other filters. */
    catalog: Record<string, number>;
    /** How many targets each camera choice would list (and CAMERA_ALL), given the catalog choice and the other filters. */
    camera: Record<string, number>;
}

/**
 * Counts the targets each catalog choice and each camera choice would list. A catalog choice is counted
 * with the camera choice applied, and a camera choice with the catalog choice applied, so every number is
 * what the list would show if that row were picked. Targets that `isIncluded` rejects (the search box, the
 * horizon box) are left out of every number.
 *
 * @param {ReadonlyArray<TargetListEntry>} targets - Every target the library lists.
 * @param {ReadonlyArray<string>} catalogOptions - The catalog choices.
 * @param {ReadonlyArray<string>} cameraNames - The configured camera names.
 * @param {string} catalog - The catalog now chosen.
 * @param {string} camera - The camera now chosen, or CAMERA_ALL.
 * @param {TargetCameraIndex | undefined} cameraIndex - The backend's camera summary.
 * @param {(target: TargetListEntry) => boolean} [isIncluded] - Keeps only the targets that pass the other filters.
 * @param {boolean} [listsEveryTargetWhenUnfiltered] - True for a list (the Planetarium's) that shows every target,
 *     unprocessed ones too, while the catalog is "All Targets" and the camera is "All Cameras" and no sort is set.
 * @return {TargetChoiceCounts} The counts by choice.
 */
export const countTargetChoices = (
    targets: ReadonlyArray<TargetListEntry>,
    catalogOptions: ReadonlyArray<string>,
    cameraNames: ReadonlyArray<string>,
    catalog: string,
    camera: string,
    cameraIndex: TargetCameraIndex | undefined,
    isIncluded: (target: TargetListEntry) => boolean = () => true,
    listsEveryTargetWhenUnfiltered = false
): TargetChoiceCounts => {
    const kept = targets.filter(isIncluded);
    const showsAll = (catalogChoice: string, cameraChoice: string): boolean =>
        listsEveryTargetWhenUnfiltered && catalogChoice === CATALOG_ALL && cameraChoice === CAMERA_ALL;
    const catalogCounts: Record<string, number> = {};
    for (const option of catalogOptions) {
        catalogCounts[option] = kept.filter(
            (target) => showsAll(option, camera) || (matchesCatalog(target, option) && matchesCamera(target, camera, cameraIndex))
        ).length;
    }
    const cameraCounts: Record<string, number> = {};
    for (const name of [CAMERA_ALL, ...cameraNames]) {
        cameraCounts[name] = kept.filter(
            (target) => showsAll(catalog, name) || (matchesCatalog(target, catalog) && matchesCamera(target, name, cameraIndex))
        ).length;
    }
    return { catalog: catalogCounts, camera: cameraCounts };
};
