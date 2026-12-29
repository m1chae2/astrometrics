/**
 * @module starCardFacts
 * @fileoverview Works out what the Planetarium's information card draws for a star: its magnitude and
 * period, the lines of its small spectrum.
 */

import type { Spectrum, StarSpectralFeatureTransfer } from '../../common/types/backendTypes';
import {
  featureWavelength, formatCatalogMagnitude, shortFeatureName, significantFeatures,
} from '../../common/utils/starDisplayFormat';
import { centerInside } from '../../common/utils/lightCurveNights';

export { brightnessByNight, centerInside, nightSlots } from '../../common/utils/lightCurveNights';

/**
 * Tells whether a value is a real number.
 *
 * @param value Any value.
 * @returns True for a finite number.
 */
const isNumber = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);

/**
 * Writes a star's catalog magnitude: the range of a variable star, else one value.
 *
 * @param star The star's library record, or null.
 * @param listed What the sky map's row says, for a star the library does not hold.
 * @returns Such as "11.73 to 12.06", or null when no catalog magnitude is known.
 */
export function magnitudeText(
  star: Spectrum | null,
  listed: { magnitude?: unknown; has_catalog_magnitude?: boolean | null },
): string | null {
  const bright = star?.vsx_bright_magnitude;
  const faint = star?.vsx_faint_magnitude;
  if (isNumber(bright) && isNumber(faint)) return `${bright.toFixed(2)} to ${faint.toFixed(2)}`;
  return (star ? formatCatalogMagnitude(star) : null) ?? formatCatalogMagnitude(listed);
}

/**
 * Writes a star's period: the catalog's, else a cycle our own measurements detected.
 *
 * @param star The star's library record, or null.
 * @returns Such as "56 days", or null when no period is known.
 */
export function periodText(star: Spectrum | null): string | null {
  const periodogram = star?.photometry?.periodogram;
  const days = star?.vsx_period_days || (periodogram?.verdict === 'detected' ? periodogram.best_period_days : null);
  if (!isNumber(days) || days <= 0) return null;
  if (days < 1) return `${(days * 24).toFixed(1)} hours`;
  return `${days < 10 ? days.toFixed(2) : Math.round(days)} days`;
}

/** One sample of a spectrum. */
export interface SpectrumPoint {
  wavelength: number;
  /** Null where nothing was measured: the curve breaks there. */
  flux: number | null;
}

/**
 * Reads a star's spectrum, from the first measured sample to the last.
 *
 * @param star The star's record.
 * @returns The samples, or none when fewer than two were measured.
 */
export function spectrumPoints(star: Spectrum | null): SpectrumPoint[] {
  const wavelengths = star?.plot_data?.wavelengths ?? [];
  const intensities = star?.plot_data?.intensities ?? [];
  const points = wavelengths.map((wavelength, index) => ({
    wavelength,
    flux: isNumber(intensities[index]) ? intensities[index] : null,
  })).filter((point) => isNumber(point.wavelength));
  const measured = points.filter((point) => point.flux !== null);
  if (measured.length < 2) return [];
  return points.slice(points.indexOf(measured[0]), points.indexOf(measured[measured.length - 1]) + 1);
}

/** A detected or possible line to mark on the small spectrum. */
export interface MarkedLine {
  name: string;
  wavelength: number;
  /** The label's row from the top (0 or 1), or null when there is no room for it. */
  row: number | null;
}

/** The short names written with Greek letters. */
const GREEK_NAMES: Record<string, string> = { 'H-alpha': 'Hα', 'H-beta': 'Hβ', 'H-gamma': 'Hγ', 'H-delta': 'Hδ' };

/**
 * Picks the lines to mark and gives each name a place where it overlaps no other. Detected lines are
 * placed before possible ones.
 *
 * @param features Every tested line.
 * @param first The first measured wavelength.
 * @param last The last measured wavelength.
 * @param width The drawing's width; the measured range fills it.
 * @param characterWidth How wide one letter of a name is, in the same units.
 * @returns The lines inside the measured range.
 */
export function markedLines(
  features: StarSpectralFeatureTransfer[] | null | undefined,
  first: number,
  last: number,
  width: number,
  characterWidth: number,
): MarkedLine[] {
  const taken: [number, number][][] = [[], []];
  return significantFeatures(features)
    .sort((a, b) => Number(b.verdict === 'detected') - Number(a.verdict === 'detected'))
    .map((feature) => ({ feature, wavelength: featureWavelength(feature) }))
    .filter(({ wavelength }) => wavelength >= first && wavelength <= last)
    .map(({ feature, wavelength }) => {
      const short = shortFeatureName(feature.name);
      const name = GREEK_NAMES[short] ?? short;
      const half = (name.length * characterWidth) / 2 + 1;
      const middle = centerInside(((wavelength - first) / (last - first || 1)) * width, name, characterWidth, width);
      const row = taken.findIndex((spans) => spans.every(([from, to]) => middle + half < from || middle - half > to));
      if (row >= 0) taken[row].push([middle - half, middle + half]);
      return { name, wavelength, row: row >= 0 ? row : null };
    });
}

/**
 * Picks at most four round wavelengths to label the axis with.
 *
 * @param first The first wavelength of the axis.
 * @param last The last.
 * @returns The wavelengths.
 */
export function wavelengthTicks(first: number, last: number): number[] {
  let ticks: number[] = [];
  for (const step of [100, 200, 500, 1000, 2000, 5000]) {
    ticks = [];
    for (let tick = Math.ceil(first / step) * step; tick <= last; tick += step) ticks.push(tick);
    if (ticks.length <= 4) break;
  }
  return ticks;
}
