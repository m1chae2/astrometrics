/**
 * @module useFilteredStarList
 * @fileoverview The Astronomy Manager's star list while a star filter chip is on: the stars that match
 * the chips, inside the picked target or in the whole library, with a name search and pages. Each row
 * shows the star's class and how likely that class is right.
 */

import { useEffect, useMemo, useState } from 'react';
import { useFilteredStarsQuery } from '../../common/queries/useFilteredStarsQuery';
import type { SelectableItem } from '../../common/components/SelectableList';
import { isStarFilterOn, type StarFilters } from '../../common/types/starFilterTypes';
import { formatClassSubtitle, formatStarListLabel } from '../../common/utils/starDisplayFormat';

/** Stars on one page of the list. */
export const FILTERED_STARS_PER_PAGE = 100;

/**
 * Fetches one page of the stars that match the chips, with a debounced name search.
 *
 * @param {StarFilters} filters The chips.
 * @param {string | undefined} targetId The target to look inside, or undefined for the whole library.
 * @param {string[] | undefined} targetIds The targets the target list shows, or undefined when nothing filters it.
 * @returns The rows, the search text and its setter, the paging and the loading state.
 */
export const useFilteredStarList = (filters: StarFilters, targetId: string | undefined, targetIds?: string[]) => {
    const isActive = isStarFilterOn(filters);
    const [filterText, setFilterText] = useState<string>('');
    const [debouncedFilterText, setDebouncedFilterText] = useState<string>('');
    const [page, setPage] = useState<number>(1);

    // Debounce the search by 250 ms, like the target star list, so typing does not flood the backend.
    useEffect(() => {
        const timer = setTimeout(() => setDebouncedFilterText(filterText), 250);
        return () => clearTimeout(timer);
    }, [filterText]);

    // A new search, scope or chip starts again at the first page.
    useEffect(() => {
        setPage(1);
    }, [debouncedFilterText, targetId, filters.measured, filters.variable, filters.emission, filters.spectralClass, filters.line, targetIds]);

    const query = useFilteredStarsQuery(
        filters,
        { target: targetId, targetIds, text: debouncedFilterText, limit: FILTERED_STARS_PER_PAGE, offset: (page - 1) * FILTERED_STARS_PER_PAGE },
        isActive,
    );
    const stars = useMemo(() => query.data?.stars ?? [], [query.data]);
    const total = query.data?.total;

    const items: SelectableItem[] = useMemo(() => stars.map((star) => ({
        id: star.id,
        value: star.id,
        label: formatStarListLabel(star.name || star.id),
        subtitle: formatClassSubtitle(star.spectral_type, star.class_probability, star.emission),
        has_spectra: star.has_spectra,
        has_photometry: star.has_photometry,
        ra: star.ra ?? undefined,
        dec: star.dec ?? undefined,
        magnitude: star.magnitude ?? undefined,
        has_catalog_magnitude: star.has_catalog_magnitude,
        spectral_type: star.spectral_type || undefined,
    })), [stars]);

    return {
        items,
        filterText,
        setFilterText,
        page,
        setPage,
        hasMore: total !== undefined && page * FILTERED_STARS_PER_PAGE < total,
        totalPages: total !== undefined ? Math.max(1, Math.ceil(total / FILTERED_STARS_PER_PAGE)) : undefined,
        isLoading: isActive && query.isLoading,
        isError: isActive && query.isError,
        retry: () => { void query.refetch(); },
    };
};
