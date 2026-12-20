import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { useTargetListQuery } from '../queries/useTargetListQuery';
import { useAstronomyListQuery } from '../queries/useAstronomyListQuery';
import { reportError } from '../utils/reportError';
import { useTargetCameraIndexQuery } from '../queries/useTargetCameraIndexQuery';
import { SelectableItem } from '../components/SelectableList';
import { updateTargetListFilter, useTargetListFilterState } from '../state/targetListFilterStore';
import {
    CAMERA_ALL,
    CATALOG_ALL,
    CATALOG_MESSIER,
    CATALOG_NGC_IC,
    CATALOG_NO_IMAGE,
    CATALOG_PLANETS,
    CATALOG_STARS,
    SORT_NEWEST,
    TargetListEntry,
    cleanTargetName,
    countTargetChoices,
    formatLastImaged,
    hasProcessedImage,
    lastImagedTime,
    matchesCamera,
    matchesCatalog,
    pickDefaultTargetId,
    sortTargets,
    targetListId,
    isTargetInList,
} from './targetListFiltering';
import type { TargetListFilterPanelProps } from '../radioList/TargetListFilterPanel';

interface Target extends TargetListEntry {
    [key: string]: unknown;
}

/** True once the kept choice has been checked against the library in this page load. */
let startupSelectionChecked = false;

/**
 * Forgets that the startup check ran, so tests can start fresh.
 */
export const resetStartupSelectionCheck = (): void => {
    startupSelectionChecked = false;
};

/**
 * Fetches, filters, sorts, and manages selection state for the target radio list
 * shown in the left-hand panel of the Image Processing, Image Viewer, Observatory
 * and Observation displays.
 *
 * Fetches the target list (and, lazily, the star list) from the backend and applies
 * the shared catalog, camera, sort and text filters. The catalog, camera and sort
 * choices are shared by every screen and saved between sessions. Also computes
 * fuzzy-matched highlighted IDs against remote ingestion folders, and auto-selects
 * the most recently imaged target that has an image when nothing is selected (or the kept choice no longer exists). A selected
 * target stays selected even when the filters hide it.
 *
 * @param {number | undefined} reloadKey - Changing this value re-triggers the target/star fetch.
 * @param {string | undefined} pendingTarget - ID of a target awaiting confirmation of selection.
 * @param {string | undefined} selectedTarget - ID of the currently selected target, if any.
 * @param {(t: string) => void} setPendingTarget - Setter invoked to mark a target as pending selection.
 * @param {(t: string) => void} [setSelectedTarget] - Optional setter invoked to confirm the selected target.
 * @param {Set<string>} [remoteTargets] - Remote ingestion folder names used to compute highlighted IDs.
 * @param {boolean} [filterProcessedOnly] - When true, restricts the list to targets with a processed/stacked image.
 * @param {boolean} [disableAutoSelect] - When true, suppresses the default selection.
 * @returns {object} List items, raw targets/stars, filter panel props, text filter state, highlighted IDs, and isLocalTarget.
 */
export const useTargetListLogic = (
    reloadKey: number | undefined,
    pendingTarget: string | undefined,
    selectedTarget: string | undefined,
    setPendingTarget: (t: string) => void,
    setSelectedTarget?: (t: string) => void,
    remoteTargets: Set<string> = new Set(),
    filterProcessedOnly: boolean = false,
    disableAutoSelect: boolean = false
) => {
    const { catalog: savedCatalog, camera: savedCamera, sort } = useTargetListFilterState();
    const [filterText, setFilterText] = useState<string>('');

    // Shared queries: multiple views consume the same cached target/star
    // lists instead of each independently fetching them on mount.
    const targetListQuery = useTargetListQuery();
    const astronomyListQuery = useAstronomyListQuery();
    const cameraIndexQuery = useTargetCameraIndexQuery();
    const targets = useMemo(() => (targetListQuery.data as Target[]) ?? [], [targetListQuery.data]);
    const stars = useMemo(() => astronomyListQuery.data ?? [], [astronomyListQuery.data]);
    const cameraIndex = cameraIndexQuery.data;

    const catalogOptions = useMemo(
        () => [CATALOG_ALL, CATALOG_MESSIER, CATALOG_NGC_IC, CATALOG_STARS, CATALOG_PLANETS, CATALOG_NO_IMAGE],
        []
    );

    // A saved choice can name something this screen (or the current
    // equipment config) no longer offers; fall back to "no filter" then.
    const catalog = catalogOptions.includes(savedCatalog) ? savedCatalog : CATALOG_ALL;
    const configuredCameraNames = useMemo(
        () => (cameraIndex?.cameras ?? []).map((cameraSummary) => cameraSummary.name),
        [cameraIndex]
    );
    const camera = configuredCameraNames.includes(savedCamera) ? savedCamera : CAMERA_ALL;

    // Callers change reloadKey (e.g. after a new ingestion) to force a
    // refresh. Force a refetch on every change except the initial mount,
    // since the queries already fetch automatically on first use.
    // The effect also re-runs when a paused display is shown again, so it
    // compares against the last key it saw and refetches only on a real change.
    const lastReloadKeyRef = useRef(reloadKey);
    useEffect(() => {
        if (lastReloadKeyRef.current === reloadKey) return;
        lastReloadKeyRef.current = reloadKey;
        targetListQuery.refetch();
        astronomyListQuery.refetch();
        cameraIndexQuery.refetch();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [reloadKey]);

    useEffect(() => {
        if (!targetListQuery.error) return;
        reportError(targetListQuery.error, 'target-list');
    }, [targetListQuery.error]);

    useEffect(() => {
        if (astronomyListQuery.error) {
            console.error(astronomyListQuery.error);
        }
    }, [astronomyListQuery.error]);

    // Computed highlighted IDs based on fuzzy matching between targets and remote folders
    const highlightedIds = useMemo(() => {
        const highlights = new Set<string>();
        if (remoteTargets.size === 0 || targets.length === 0) return highlights;

        const normalize = (s: string) => s.replace(/[_\s]/g, '').toLowerCase();
        const remoteNorm = new Set(Array.from(remoteTargets).map(normalize));

        targets.forEach((t) => {
            const val = typeof t === 'string' ? t : targetListId(t);
            if (remoteNorm.has(normalize(val))) {
                highlights.add(val);
            }
        });
        return highlights;
    }, [targets, remoteTargets]);

    const applyTextFilter = useCallback(
        (t: Target) => {
            if (!filterText || filterText.trim() === '') return true;
            const needle = filterText.trim().toLowerCase();
            const nameRaw = typeof t === 'string' ? t : String(t.name ?? t.id ?? '');
            return cleanTargetName(nameRaw).toLowerCase().includes(needle);
        },
        [filterText]
    );

    // Memoized Filtered Targets
    const filteredTargets = useMemo(() => {
        const matching = targets.filter(
            (t) =>
                matchesCatalog(t, catalog) &&
                matchesCamera(t, camera, cameraIndex) &&
                applyTextFilter(t) &&
                (!filterProcessedOnly || hasProcessedImage(t))
        );
        return sortTargets(matching, sort, camera, cameraIndex);
    }, [targets, catalog, camera, cameraIndex, sort, applyTextFilter, filterProcessedOnly]);

    // Default selection. When nothing is selected, or the choice kept from the last run
    // names a target the library no longer has (checked once per page load), every display
    // starts on the most recently imaged target that has an image. The choice is made from
    // the whole library, not the filtered list, so a filter or night view never changes it.
    const cameraIndexReady = !cameraIndexQuery.isLoading;
    useEffect(() => {
        if (disableAutoSelect || targets.length === 0 || !cameraIndexReady) return;
        const normalize = (name: string) => name.replace(/[_\s]/g, '').toLowerCase();
        const known = (id: string) => targets.some((t) => normalize(typeof t === 'string' ? t : targetListId(t)) === normalize(id))
            || Array.from(remoteTargets).some((name) => normalize(name) === normalize(id));
        const isFirstCheck = !startupSelectionChecked;
        startupSelectionChecked = true;
        const hasChoice = !!(selectedTarget || pendingTarget);
        const choiceIsStale = isFirstCheck && !!selectedTarget && !known(selectedTarget);
        if (hasChoice && !choiceIsStale) return;
        const defaultId = pickDefaultTargetId(targets, cameraIndex);
        if (!defaultId) return;
        setPendingTarget(defaultId);
        if (setSelectedTarget) {
            setSelectedTarget(defaultId);
        }
    }, [targets, cameraIndex, cameraIndexReady, selectedTarget, pendingTarget, setPendingTarget, setSelectedTarget, disableAutoSelect, remoteTargets]);

    // Output formatting - Memoized
    const filteredItems: SelectableItem[] = useMemo(() => {
        return filteredTargets.map((target: any) => {
            let value: string;
            let label: string;

            if (typeof target === 'string') {
                value = target;
                label = target.replace(/_/g, ' ');
            } else {
                value = String(target.id || target.name || '');
                label = String(target.name || target.id || '').replace(/_/g, ' ');

                // Final fallback if object is empty or missing expected fields
                if (!value) value = 'unknown';
                if (!label) label = 'Unknown Object';
            }

            return {
                id: value,
                value: value,
                label: label,
                isProcessed: typeof target === 'string' ? false : hasProcessedImage(target),
                // Under "Newest" the date explains the order.
                subtitle: sort === SORT_NEWEST && typeof target !== 'string'
                    ? formatLastImaged(lastImagedTime(target, camera, cameraIndex)) ?? 'No frames'
                    : undefined,
            };
        });
    }, [filteredTargets, camera, cameraIndex, sort]);

    // How many targets each catalog row would list, with the camera choice, the search box and the
    // processed-only rule applied, so the numbers follow the list. The camera rows keep their library-wide
    // number here; the Planetarium counts them with its horizon box too.
    const choiceCounts = useMemo(
        () => countTargetChoices(
            targets,
            catalogOptions,
            configuredCameraNames,
            catalog,
            camera,
            cameraIndex,
            (target) => applyTextFilter(target as Target) && (!filterProcessedOnly || hasProcessedImage(target))
        ),
        [targets, catalogOptions, configuredCameraNames, catalog, camera, cameraIndex, applyTextFilter, filterProcessedOnly]
    );

    const filterPanel: TargetListFilterPanelProps = useMemo(
        () => ({
            catalogOptions,
            selectedCatalog: catalog,
            onCatalogChange: (nextCatalog: string) => updateTargetListFilter({ catalog: nextCatalog }),
            cameras: cameraIndex?.cameras ?? [],
            selectedCamera: camera,
            onCameraChange: (nextCamera: string) => updateTargetListFilter({ camera: nextCamera }),
            sort,
            onSortChange: (nextSort) => updateTargetListFilter({ sort: nextSort }),
            catalogCounts: choiceCounts.catalog,
        }),
        [catalogOptions, catalog, cameraIndex, camera, sort, choiceCounts]
    );

    return {
        items: filteredItems,
        targets,
        stars,
        isLoading: targetListQuery.isLoading,
        /** True when the target list could not be loaded. */
        isError: targetListQuery.isError,
        /** Loads the target list again. */
        refetchTargets: () => { void targetListQuery.refetch(); },
        filterPanel,
        /** The backend's per-target camera summary, or undefined while it loads. */
        cameraIndex,
        filterText,
        setFilterText,
        highlightedIds: highlightedIds,
        isLocalTarget: isTargetInList(targets, selectedTarget ?? '')
    };
};
