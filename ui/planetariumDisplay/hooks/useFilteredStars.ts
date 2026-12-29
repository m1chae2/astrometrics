/**
 * @module useFilteredStars
 * @fileoverview The stars that match the filter chips, for the Planetarium: the rows of the left column's
 * star list, and the same stars as sky map sources, each drawn in its class color, so the sky shows only
 * the filtered stars.
 */

import React, { useMemo, useState } from 'react';
import { useFilteredStarsQuery } from '../../common/queries/useFilteredStarsQuery';
import type { SelectableItem } from '../../common/components/SelectableList';
import type { PlanetariumSource } from '../../common/types/planetariumTypes';
import { isStarFilterOn, type StarFilters } from '../../common/types/starFilterTypes';
import { formatClassSubtitle, formatStarListLabel } from '../../common/utils/starDisplayFormat';
import { starColorClass } from '../utils/starColor';

/**
 * Most stars a filtered list may have to be drawn whole at any zoom. A longer list follows the zoom
 * rule (fainter stars appear as the view narrows), like a large spectral class.
 */
export const ALWAYS_SHOW_FILTERED_MAX_STARS = 200;

/** What `useFilteredStars` gives back. */
export interface FilteredStars {
  /** True when a chip that filters stars is on. */
  isActive: boolean;
  /** The list rows, after the name search. */
  items: SelectableItem[];
  /** The name search text. */
  filterText: string;
  /** Sets the name search text. */
  setFilterText: React.Dispatch<React.SetStateAction<string>>;
  /** The stars to draw on the sky, each in its class color; empty while no star chip is on. */
  sources: PlanetariumSource[];
  /** Whether the stars are still loading. */
  isLoading: boolean;
  /** Whether the stars could not be loaded. */
  isError: boolean;
  /** Asks for the stars again after a failure. */
  retry: () => void;
}

/**
 * Loads the stars that match the chips and turns them into list rows and sky map sources.
 *
 * @param {StarFilters} filters The chips.
 * @param {string | undefined} target The target to look inside, or undefined for the whole library.
 * @param {string[] | undefined} targetIds The targets the target list shows, or undefined when nothing filters it.
 *   The chip counts cover the same targets, so the list and the counts agree.
 * @returns {FilteredStars} The list rows, the sky sources and the loading state.
 */
export const useFilteredStars = (
  filters: StarFilters,
  target: string | undefined,
  targetIds?: string[],
): FilteredStars => {
  const isActive = isStarFilterOn(filters);
  const [filterText, setFilterText] = useState<string>('');
  const query = useFilteredStarsQuery(filters, { target, targetIds }, isActive);
  const rows = useMemo(() => (isActive ? (query.data?.stars ?? []) : []), [isActive, query.data]);

  const items = useMemo<SelectableItem[]>(() => {
    const needle = filterText.trim().toLowerCase();
    const matching = needle ? rows.filter((row) => `${row.name} ${row.id}`.toLowerCase().includes(needle)) : rows;
    return matching.map((row) => ({
      id: row.id,
      value: row.id,
      label: formatStarListLabel(row.name || row.id),
      subtitle: formatClassSubtitle(row.spectral_type, row.class_probability, row.emission),
      has_spectra: row.has_spectra,
      has_photometry: row.has_photometry,
      ra: row.ra ?? undefined,
      dec: row.dec ?? undefined,
      magnitude: row.magnitude ?? undefined,
      has_catalog_magnitude: row.has_catalog_magnitude,
      spectral_type: row.spectral_type || undefined,
    }));
  }, [rows, filterText]);

  const sources = useMemo<PlanetariumSource[]>(() => {
    const drawn = rows
      .filter((row) => typeof row.ra === 'number' && typeof row.dec === 'number')
      .map<PlanetariumSource>((row) => ({
        id: row.id,
        ra: row.ra as number,
        dec: row.dec as number,
        name: row.name || row.id,
        spectral_type: row.spectral_type || undefined,
        magnitude: row.magnitude ?? undefined,
        has_catalog_magnitude: row.has_catalog_magnitude,
        has_spectra: !!row.has_spectra,
        has_photometry: !!row.has_photometry,
        type: 'star',
        colorClass: starColorClass({ ownSpectralType: row.spectral_type }),
      }));
    // A short list is drawn whole at any zoom, so none of its few stars is missed.
    return drawn.length <= ALWAYS_SHOW_FILTERED_MAX_STARS
      ? drawn.map((source) => ({ ...source, alwaysShow: true }))
      : drawn;
  }, [rows]);

  return {
    isActive,
    items,
    filterText,
    setFilterText,
    sources,
    isLoading: isActive && query.isLoading,
    isError: isActive && query.isError,
    retry: () => { void query.refetch(); },
  };
};
