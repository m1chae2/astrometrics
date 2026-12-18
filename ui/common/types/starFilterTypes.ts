/**
 * @module starFilterTypes
 * @fileoverview The star filters of the count chip row, shared by the Planetarium and the Astronomy
 * Manager, and the rows `stars:query_filtered` answers with.
 */

/** Which chips are on. Every chip that is on narrows the stars (the filters combine with AND). */
export interface StarFilters {
  /** Stars that have a spectrum or photometry. */
  measured: boolean;
  /** Stars whose period or dip search found something. */
  variable: boolean;
  /** Emission-line stars. */
  emission: boolean;
  /** One spectral class letter (O to M, C or W), or null for any. */
  spectralClass: string | null;
  /** One spectral line name (such as "H-alpha"), or null for any. */
  line: string | null;
  /** Filters the target list to galaxy targets. It does not filter stars. */
  galaxies: boolean;
}

/** All chips off. */
export const NO_STAR_FILTERS: StarFilters = {
  measured: false, variable: false, emission: false, spectralClass: null, line: null, galaxies: false,
};

/**
 * Tells whether any chip that filters stars is on (the Galaxies chip filters targets, so it does not count).
 *
 * @param {StarFilters} filters The chips.
 * @returns {boolean} True when the star list must be filtered.
 */
export function isStarFilterOn(filters: StarFilters): boolean {
  return filters.measured || filters.variable || filters.emission || filters.spectralClass !== null || filters.line !== null;
}

/** One star of a filtered list (`stars:query_filtered`), as the summary rows of the star lists. */
export interface FilteredStarRow {
  id: string;
  name: string;
  ra: number | null;
  dec: number | null;
  magnitude: number | null;
  /** The library's verdict that `magnitude` is a real catalog magnitude. */
  hasCatalogMagnitude?: boolean;
  /** The class letter our own spectrum gave, empty when none. */
  spectralType: string;
  hasSpectra: boolean;
  hasPhotometry: boolean;
  targetIds?: string[];
  /** How likely the measured class is right (0 to 1), or null when the star has no probability. */
  classProbability: number | null;
  /** True for an emission-line star, whose class has no probability by design. */
  emission?: boolean;
}

/** What `stars:query_filtered` sends: one page of stars and how many match in all. */
export interface FilteredStarsAnswer {
  stars: FilteredStarRow[];
  total: number;
}
