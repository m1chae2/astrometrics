/**
 * @file OverlayLegend.tsx
 * @description A small key in the viewer's header, after its title, that says what the Astrometry overlay's colors
 * mean: identified stars, stars with photometry, stars with a spectrum, and galaxies and nebulae. Each entry
 * has a colored dot, a word and how many there are. Every kind is always listed, even at zero, so the key
 * reads the same on every stack. It shows
 * only while the overlay is on. It is plain text with no clicks; the viewers put it in their header with
 * `SectionPanel`'s `titleEnd`, so it never covers the picture.
 */
import React from 'react';
import type { AstrometryOverlayObject, AstrometryOverlayStar } from '../services/astronomyService';

/** One entry of the key. */
export interface LegendEntry {
  /** What the color marks, as a CSS class suffix: `identified`, `photometry`, `spectroscopy` or `object`. */
  kind: 'identified' | 'photometry' | 'spectroscopy' | 'object';
  /** The word shown. */
  label: string;
  /** How many there are. */
  count: number;
}

/**
 * Names the objects' kinds in a few words.
 *
 * @param objects The galaxies, nebulae and groups on the overlay.
 * @returns "Galaxies", "Nebulae" or "Galaxies & nebulae".
 */
function objectWord(objects: readonly AstrometryOverlayObject[]): string {
  const hasNebula = objects.some((object) => object.kind === 'nebula');
  const hasGalaxy = objects.some((object) => object.kind !== 'nebula');
  if (hasNebula && hasGalaxy) return 'Galaxies & nebulae';
  return hasNebula ? 'Nebulae' : 'Galaxies';
}

/**
 * Counts the overlay's stars and objects by the color they are drawn in.
 *
 * A star with a spectrum counts as spectroscopy even when it also has photometry, as it is drawn. Stars
 * that are detections with no catalog star, or catalog stars with no detection, are not counted.
 *
 * @param stars The overlay stars.
 * @param objects The overlay galaxies, nebulae and groups.
 * @returns The four entries, even at zero, in a fixed order.
 */
export function legendEntries(
  stars: readonly AstrometryOverlayStar[], objects: readonly AstrometryOverlayObject[]
): LegendEntry[] {
  const named = stars.filter((star) => !star.match_kind || star.match_kind === 'matched');
  const spectroscopy = named.filter((star) => star.has_spectroscopy).length;
  const photometry = named.filter((star) => !star.has_spectroscopy && star.has_photometry).length;
  const entries: LegendEntry[] = [
    { kind: 'identified', label: 'Identified', count: named.length - spectroscopy - photometry },
    { kind: 'photometry', label: 'Photometry', count: photometry },
    { kind: 'spectroscopy', label: 'Spectroscopy', count: spectroscopy },
    { kind: 'object', label: objectWord(objects), count: objects.length },
  ];
  return entries;
}

/** Props for OverlayLegend. */
interface Props {
  /** The overlay stars. */
  stars: readonly AstrometryOverlayStar[];
  /** The overlay galaxies, nebulae and groups. */
  objects: readonly AstrometryOverlayObject[];
}

/**
 * Draws the key.
 *
 * @param props See `Props`.
 * @returns The key.
 */
export const OverlayLegend: React.FC<Props> = ({ stars, objects }) => {
  const entries = legendEntries(stars, objects);
  return (
    <div className="overlay-legend" data-testid="overlay-legend" aria-label="Overlay colors">
      {entries.map((entry) => (
        <span key={entry.kind} className="overlay-legend__entry">
          <span className={`overlay-legend__dot overlay-legend__dot--${entry.kind}`} aria-hidden="true" />
          {`${entry.label} ${entry.count}`}
        </span>
      ))}
    </div>
  );
};
