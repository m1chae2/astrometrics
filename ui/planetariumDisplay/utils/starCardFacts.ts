/**
 * @module starCardFacts
 * @fileoverview Works out what the Planetarium's information card draws for a star: its magnitude and
 * period, the lines of its small spectrum, and its brightness points night by night.
 */

import type { Spectrum, StarSpectralFeatureTransfer } from '../../common/types/backendTypes';
import {
  featureWavelength, formatCatalogMagnitude, plottedLightCurve, shortFeatureName, significantFeatures,
} from '../../common/utils/starDisplayFormat';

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
  listed: { magnitude?: unknown; hasCatalogMagnitude?: boolean | null },
): string | null {
  const bright = star?.vsxBrightMagnitude;
  const faint = star?.vsxFaintMagnitude;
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
  const days = star?.vsxPeriodDays || (periodogram?.verdict === 'detected' ? periodogram.bestPeriodDays : null);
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
  const wavelengths = star?.plotData?.wavelengths ?? [];
  const intensities = star?.plotData?.intensities ?? [];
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
 * Keeps a label centered on a place inside the drawing.
 *
 * @param at Where the label wants its middle.
 * @param text The label.
 * @param characterWidth How wide one letter is.
 * @param width The drawing's width.
 * @returns The label's middle.
 */
export function centerInside(at: number, text: string, characterWidth: number, width: number): number {
  const half = (text.length * characterWidth) / 2;
  return Math.min(Math.max(at, half), width - half);
}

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

/** One brightness point of a night. */
export interface BrightnessPoint {
  /** Milliseconds since 1970. */
  at: number;
  value: number;
}

/** The brightness of a star, night by night. */
export interface Brightness {
  nights: { label: string; points: BrightnessPoint[] }[];
  /** True when the values are magnitudes, so smaller is brighter. */
  isMagnitude: boolean;
}

/**
 * Sorts a star's brightness measurements into nights. Saturated and unmeasured points are left out. A
 * night runs from noon to noon.
 *
 * @param star The star's record.
 * @returns The nights, oldest first; none when fewer than two points can be drawn.
 */
export function brightnessByNight(star: Spectrum | null): Brightness {
  const series = plottedLightCurve(star?.photometry);
  const points = series.timestamps
    .map((stamp, index) => ({ at: Date.parse(stamp), value: series.values[index] }))
    .filter((point) => isNumber(point.at))
    .sort((a, b) => a.at - b.at);
  const nights = new Map<string, BrightnessPoint[]>();
  for (const { at, value } of points) {
    const night = new Date(at - 12 * 3600 * 1000).toDateString();
    nights.set(night, [...(nights.get(night) ?? []), { at, value }]);
  }
  return {
    nights: points.length < 2 ? [] : Array.from(nights, ([night, nightPoints]) => ({
      label: new Date(night).toLocaleDateString('en-US', { month: 'short', day: 'numeric' }),
      points: nightPoints,
    })),
    isMagnitude: series.isMagnitude,
  };
}

/** Where one night lies across the drawing. */
export interface NightSlot {
  left: number;
  width: number;
  /** The date under the night and its middle, or null when it does not fit. */
  label: { text: string; middle: number } | null;
}

/**
 * Lays the nights side by side on one time scale, so a short night is narrower than a long one, with a
 * small gap between them. Each night gets its date where it fits.
 *
 * @param nights The nights, oldest first.
 * @param width The drawing's width.
 * @param gap The space between two nights.
 * @param characterWidth How wide one letter of a date is.
 * @returns One slot for each night.
 */
export function nightSlots(
  nights: Brightness['nights'], width: number, gap: number, characterWidth: number,
): NightSlot[] {
  const lengths = nights.map(({ points }) => points[points.length - 1].at - points[0].at);
  const total = lengths.reduce((sum, length) => sum + length, 0);
  // Every night keeps a little room, so one with a single point still shows. Many nights get narrower gaps.
  const space = nights.length > 1 ? Math.min(gap, width / (4 * nights.length)) : 0;
  const least = Math.min(8, (width - space * (nights.length - 1)) / nights.length);
  const rest = width - space * (nights.length - 1) - least * nights.length;
  let left = 0;
  let labelsEnd = -Infinity;
  return nights.map((night, index) => {
    const slotWidth = least + rest * (total === 0 ? 1 / nights.length : lengths[index] / total);
    const middle = centerInside(left + slotWidth / 2, night.label, characterWidth, width);
    const half = (night.label.length * characterWidth) / 2;
    const fits = middle - half > labelsEnd + 3;
    if (fits) labelsEnd = middle + half;
    const slot = { left, width: slotWidth, label: fits ? { text: night.label, middle } : null };
    left += slotWidth + space;
    return slot;
  });
}
