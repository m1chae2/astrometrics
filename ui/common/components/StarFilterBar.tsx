/**
 * @module StarFilterBar
 * @fileoverview The row of star filter chips above the Planetarium's sky and the Astronomy Manager's
 * lists: Stars, Variable, Emission and Galaxies, then one chip for each spectral
 * class O to M, carbon stars (C) and Wolf-Rayet stars (WR). Each chip is a toggle with a count. The chips combine: every chip that is on narrows
 * the stars. The counts cover the scope (one target, or the whole library) and do not change when a
 * chip is turned on. A screen can put its own
 * controls at the right end of the bar (the Planetarium puts its sky controls there).
 */

import React from 'react';
import { Badge } from './Badge';
import { ToolbarDivider } from './Toolbar';
import type { PlanetariumCounts } from '../types/planetariumTypes';
import type { StarFilters } from '../types/starFilterTypes';
import './starFilterBar.css';

/** The spectral class chips, hottest first, then carbon stars and Wolf-Rayet stars. `letter` is the class letter the library uses. */
export const STAR_FILTER_CLASSES = [
  { letter: 'O', label: 'O', title: 'O' }, { letter: 'B', label: 'B', title: 'B' }, { letter: 'A', label: 'A', title: 'A' },
  { letter: 'F', label: 'F', title: 'F' }, { letter: 'G', label: 'G', title: 'G' }, { letter: 'K', label: 'K', title: 'K' },
  { letter: 'M', label: 'M', title: 'M' }, { letter: 'C', label: 'C', title: 'C (carbon)' },
  { letter: 'W', label: 'WR', title: 'W (Wolf-Rayet)' },
] as const;

/** The toggle chips before Galaxies: what each filters and its tooltip. */
const TOGGLE_CHIPS = [
  { key: 'measured', label: 'Stars', title: 'Stars with photometry or a spectrum' },
  { key: 'variable', label: 'Variable', title: 'Stars whose period or dip search found something' },
  { key: 'emission', label: 'Emission', title: 'Stars whose spectrum shows their own emission lines' },
] as const;

/** Props for StarFilterBar. */
export interface StarFilterBarProps {
  /** Which chips are on. */
  filters: StarFilters;
  /** Called with the new chips when one is toggled or the filters are cleared. */
  onChange: (filters: StarFilters) => void;
  /** The counts, or undefined while they load or when they could not be loaded. */
  counts: PlanetariumCounts | undefined;
  /** The target the counts cover, or undefined for the whole library. */
  scopeLabel: string | undefined;
  /** Whether the counts are still loading. */
  isLoading: boolean;
  /** Keeps the bar on one line: the chips shrink and scroll sideways instead of wrapping. */
  singleRow?: boolean;
  /** Controls to place at the right end of the bar (the bar wraps to a second line when they do not fit). */
  children?: React.ReactNode;
}

/**
 * Formats a count for a chip, or a dash while it is not known.
 *
 * @param {number | undefined} value The count.
 * @returns {string} The text.
 */
function countText(value: number | undefined): string {
  return typeof value === 'number' ? value.toLocaleString('en-US') : '—';
}

/**
 * Draws the filter chips.
 *
 * @func StarFilterBar
 * @param {StarFilterBarProps} props The chips, their counts and the controls at the right end.
 * @returns {React.ReactElement} The bar.
 */
export const StarFilterBar: React.FC<StarFilterBarProps> = ({ filters, onChange, counts, scopeLabel, isLoading, singleRow = false, children }) => {
  const scope = scopeLabel ? `in ${scopeLabel}` : 'in the library';
  return (
    <div className={`star-filter-bar${singleRow ? ' star-filter-bar--single-row' : ''}`} data-testid="star-filter-bar">
      <div
        className="star-filter-bar__chips"
        role="group"
        aria-label={`Star filters, counts ${scope}`}
        aria-busy={isLoading}
      >
        {TOGGLE_CHIPS.map((chip) => (
          <Badge
            key={chip.key}
            appearance="plain"
            title={chip.title}
            data-chip={chip.key}
            pressed={filters[chip.key]}
            onClick={() => onChange({ ...filters, [chip.key]: !filters[chip.key] })}
            value={countText(counts?.[chip.key])}
            icon={<span className={`star-filter-bar__dot star-filter-bar__dot--${chip.key}`} aria-hidden="true" />}
          >
            {chip.label}
          </Badge>
        ))}
        <Badge
          appearance="plain"
          title="Show only the galaxy targets in the target list"
          data-chip="galaxies"
          pressed={filters.galaxies}
          onClick={() => onChange({ ...filters, galaxies: !filters.galaxies })}
          value={countText(counts?.galaxies)}
          icon={<span className="star-filter-bar__dot star-filter-bar__dot--galaxies" aria-hidden="true" />}
        >
          Galaxies
        </Badge>
        <ToolbarDivider />
        {STAR_FILTER_CLASSES.map(({ letter, label, title }) => (
          <Badge
            key={letter}
            appearance="plain"
            title={`Stars measured as class ${title}`}
            data-chip={`class-${letter}`}
            pressed={filters.spectralClass === letter}
            onClick={() => onChange({ ...filters, spectralClass: filters.spectralClass === letter ? null : letter })}
            value={countText(counts ? (counts.classes?.[letter] ?? 0) : undefined)}
            icon={<span className={`star-filter-bar__dot star-filter-bar__dot--class-${letter.toLowerCase()}`} aria-hidden="true" />}
          >
            {label}
          </Badge>
        ))}
      </div>
      {children && <div className="star-filter-bar__trailing">{children}</div>}
    </div>
  );
};
