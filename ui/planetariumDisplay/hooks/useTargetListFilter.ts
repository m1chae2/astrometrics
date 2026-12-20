/**
 * @file useTargetListFilter.ts
 * @description The Planetarium's target list filters: the shared target
 * filter (Image Processing's Filter Targets panel), the "Below" horizon
 * badge, and the "Only targets above the horizon" box. It turns the library's target list into the
 * rows the left column shows.
 */

import React, { useCallback, useMemo } from 'react';
import { normalizeTargetName, type HorizonCheck } from './useTargetsBelowHorizon';
import { usePersistentFlag } from '../../common/hooks/usePersistentFlag';
import type { SelectableItem } from '../../common/components/SelectableList';
import type { TargetListFilterPanelProps } from '../../common/radioList/TargetListFilterPanel';
import type { TargetCameraIndex } from '../../common/services/backendApi';
import {
  CAMERA_ALL, CATALOG_ALL, SORT_ALPHABETICAL, countTargetChoices, targetListId,
  type TargetListEntry,
} from '../../common/hooks/targetListFiltering';

// Browser storage key for the "Only targets above the horizon" choice, and the key it was saved
// under before keys took the `astrometrics:` form. It is a per-viewer convenience, so the list
// still works when storage is blocked.
const ABOVE_HORIZON_ONLY_STORAGE_KEY = 'astrometrics:planetarium:aboveHorizonOnly';

/** What `useTargetListFilter` needs from the display. */
export interface TargetListFilterInput {
  /** The shared target filter's choices and setters (`useTargetListLogic().filterPanel`). */
  filterPanel: TargetListFilterPanelProps | undefined;
  /** The library's target list with the shared filter and sort applied. */
  filteredEntries: SelectableItem[] | undefined;
  /** The target browser's rows (with star counts), in their own order. */
  browserItems: SelectableItem[];
  /** Which targets are under the horizon, or null until the site is known. */
  horizonCheck: HorizonCheck | null;
  /** The library's targets, before any filter; the rows' counts in the filter panel are taken from them. */
  targets?: ReadonlyArray<TargetListEntry>;
  /** The backend's camera summary, which says which targets each camera imaged. */
  cameraIndex?: TargetCameraIndex;
}

/** What `useTargetListFilter` gives back. */
export interface TargetListFilter {
  /** True when the "Above horizon only" box is ticked. */
  isAboveHorizonOnly: boolean;
  /** Ticks or clears the "Above horizon only" box and saves the choice for this viewer. */
  handleAboveHorizonOnlyChange: (event: React.ChangeEvent<HTMLInputElement>) => void;
  /** True when the shared filter hides some targets (a catalog or a camera is set). */
  isShowFilterOn: boolean;
  /** The target rows after the shared filter and sort, before the horizon box. */
  filteredTargetItems: SelectableItem[];
  /** The target rows the list shows: with the "Below" badge, and without the hidden ones. */
  targetListItems: SelectableItem[];
  /** Says why the target list is empty. */
  emptyMessage: string;
  /**
   * The shared filter panel with a count on every catalog and camera row: the number of targets the list
   * would show if that row were picked, with the search box and the horizon box applied. Undefined while
   * the shared filter is.
   */
  countedFilterPanel: TargetListFilterPanelProps | undefined;
}

/**
 * Applies the shared target filter and the horizon box to the Planetarium's target list.
 *
 * @param input The filter, the rows and the horizon check (see `TargetListFilterInput`).
 * @returns The rows to show, the pickers' state and the horizon box (see `TargetListFilter`).
 */
export const useTargetListFilter = ({
  filterPanel, filteredEntries, browserItems, horizonCheck, targets, cameraIndex,
}: TargetListFilterInput): TargetListFilter => {
  const [isAboveHorizonOnly, setIsAboveHorizonOnly] = usePersistentFlag(ABOVE_HORIZON_ONLY_STORAGE_KEY, false);

  /**
   * Turns the "Only targets above the horizon" filter on or off and saves the choice for this viewer.
   *
   * @param event The checkbox change.
   */
  const handleAboveHorizonOnlyChange = useCallback((event: React.ChangeEvent<HTMLInputElement>) => {
    setIsAboveHorizonOnly(event.target.checked);
  }, [setIsAboveHorizonOnly]);

  // `filteredEntries` is the library's target list with the shared filter and
  // sort applied; the rows themselves come from the target browser (with star
  // counts), put in the filtered order.
  const isTargetFilterInUse = !!filterPanel
    && (filterPanel.selectedCatalog !== CATALOG_ALL
      || filterPanel.selectedCamera !== CAMERA_ALL
      || filterPanel.sort !== SORT_ALPHABETICAL);

  const filteredTargetItems = useMemo(() => {
    if (!isTargetFilterInUse || !filteredEntries) return browserItems;
    const browserItemsByName = new Map(browserItems.map((item) => [normalizeTargetName(item.id), item]));
    const orderedItems: SelectableItem[] = [];
    const added = new Set<string>();
    for (const entry of filteredEntries) {
      const match = browserItemsByName.get(normalizeTargetName(entry.id))
        ?? browserItemsByName.get(normalizeTargetName(entry.label));
      if (match && !added.has(match.id)) {
        added.add(match.id);
        orderedItems.push(match);
      }
    }
    return orderedItems;
  }, [browserItems, filteredEntries, isTargetFilterInUse]);

  // The target list with the "Below" badge added, and, when the filter is on,
  // only the targets that are above the horizon. A target with no coordinates
  // cannot be checked, so it gets no badge and the filter hides it.
  const targetListItems = useMemo(() => {
    if (!horizonCheck) return filteredTargetItems;
    const markedItems = filteredTargetItems.map((item) => {
      const key = normalizeTargetName(item.id);
      return horizonCheck.belowHorizon.has(key)
        ? { ...item, isBelowHorizon: true }
        : item;
    });
    if (!isAboveHorizonOnly) return markedItems;
    return markedItems.filter((item) => {
      const key = normalizeTargetName(item.id);
      return horizonCheck.checked.has(key) && !horizonCheck.belowHorizon.has(key);
    });
  }, [filteredTargetItems, horizonCheck, isAboveHorizonOnly]);

  const isShowFilterOn = !!filterPanel
    && (filterPanel.selectedCatalog !== CATALOG_ALL || filterPanel.selectedCamera !== CAMERA_ALL);

  // Says why the target list is empty: nothing loaded, the shared filter, or the horizon box.
  const emptyMessage = browserItems.length === 0
    ? 'No targets found.'
    : isAboveHorizonOnly && horizonCheck && filteredTargetItems.length > 0
    ? 'No targets are above the horizon.'
    : 'No targets match the filter.';

  // The panel's counts follow the list: the search box (the browser rows) and the horizon box apply to
  // every number, and a row's number is what the list would show if it were picked.
  const countedFilterPanel = useMemo(() => {
    if (!filterPanel || !targets) return filterPanel;
    const searchedIds = new Set(browserItems.map((item) => normalizeTargetName(item.id)));
    const isIncluded = (target: TargetListEntry): boolean => {
      const key = normalizeTargetName(targetListId(target));
      if (!searchedIds.has(key)) return false;
      if (!isAboveHorizonOnly || !horizonCheck) return true;
      return horizonCheck.checked.has(key) && !horizonCheck.belowHorizon.has(key);
    };
    const counts = countTargetChoices(
      targets,
      filterPanel.catalogOptions,
      filterPanel.cameras.map((camera) => camera.name),
      filterPanel.selectedCatalog,
      filterPanel.selectedCamera,
      cameraIndex,
      isIncluded,
      filterPanel.sort === SORT_ALPHABETICAL,
    );
    return { ...filterPanel, catalogCounts: counts.catalog, cameraCounts: counts.camera };
  }, [filterPanel, targets, browserItems, isAboveHorizonOnly, horizonCheck, cameraIndex]);

  return {
    countedFilterPanel,
    isAboveHorizonOnly,
    handleAboveHorizonOnlyChange,
    isShowFilterOn,
    filteredTargetItems,
    targetListItems,
    emptyMessage,
  };
};
