/**
 * @fileoverview Formatting helpers that turn a stellar object's raw fields
 * into short text: list labels, list subtitles, coordinates, and the choice
 * of light-curve series to plot. The Astronomy Manager, the planetarium and
 * the FITS viewer's star labels all use it, so it lives in ui/common.
 */

import {
    StarPhotometryTransfer,
    StarSpectralFeatureTransfer,
    StarSpectroscopyTransfer,
} from '../types/backendTypes';

/** Prefix of an id given to a star found in an image but never matched to a catalog. */
const POSITION_ONLY_STAR_ID_PATTERN = /^FIELD_J(-?\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)$/;

/** Longest run of digits shown whole; a longer catalog number is shortened to its last digits. */
const LONGEST_WHOLE_NUMBER_LENGTH = 8;

/** How many trailing digits of a long catalog number stay visible. */
const VISIBLE_TRAILING_DIGITS = 6;

/** The light curve values chosen for plotting, with the axis title that describes them. */
export interface LightCurveSeries {
    /** One value per timestamp, in the units named by `axisTitle`. */
    values: number[];
    /** Text for the plot's vertical axis. */
    axisTitle: string;
    /** True when the values are magnitudes, which are plotted with brighter at the top. */
    isMagnitude: boolean;
}

/** The object-type markers SIMBAD puts before a name: "* ", "** ", "V* " and "NAME ". */
const SIMBAD_NAME_MARKER_PATTERN = /^(?:\*\*|\*|V\*|NAME)\s+/;

/**
 * Removes the marker SIMBAD puts before a name to say what kind of object it is.
 *
 * "* alf Lyr" becomes "alf Lyr", "** 61 Cyg" becomes "61 Cyg", "V* R Lyr" becomes "R Lyr" and
 * "NAME Vega" becomes "Vega". Other catalog prefixes (HD, HR, Gaia DR3) stay. Only the shown text changes,
 * never the star's stored id.
 *
 * @param name A star name or alias.
 * @returns The name without its leading marker, or the name unchanged when it has none.
 */
export function formatStarDisplayName(name: string): string {
    const stripped = name.trim().replace(SIMBAD_NAME_MARKER_PATTERN, '').trim();
    return stripped === '' ? name : stripped;
}

/**
 * Shortens a star's name so the part that tells stars apart stays visible.
 *
 * A long catalog number keeps its start and its last digits
 * ("Gaia DR3 1327617929278818176" becomes "Gaia DR3 …818176"), and a
 * position-only id becomes its sky position ("10.00 +39.58"; the subtitle
 * says it has no catalog match).
 * Any other name is returned unchanged.
 *
 * @param rawStarName The star's name or id.
 * @returns The short label to show in a list row.
 */
export function formatStarListLabel(rawStarName: string): string {
    const starName = formatStarDisplayName(rawStarName);
    const positionMatch = POSITION_ONLY_STAR_ID_PATTERN.exec(starName);
    if (positionMatch) {
        const rightAscensionDegrees = Number(positionMatch[1]).toFixed(2);
        const declinationDeg = Number(positionMatch[2]);
        const declinationText = `${declinationDeg >= 0 ? '+' : '-'}${Math.abs(declinationDeg).toFixed(2)}`;
        return `${rightAscensionDegrees} ${declinationText}`;
    }

    const longNumberMatch = /^(.*\D)(\d+)$/.exec(starName);
    if (longNumberMatch && longNumberMatch[2].length > LONGEST_WHOLE_NUMBER_LENGTH) {
        const trailingDigits = longNumberMatch[2].slice(-VISIBLE_TRAILING_DIGITS);
        return `${longNumberMatch[1]}…${trailingDigits}`;
    }
    return starName;
}

/**
 * Formats a magnitude when the library says it is a real catalog magnitude.
 *
 * @param star The star record: its magnitude and the library's `hasCatalogMagnitude` verdict.
 * @returns The magnitude to two decimals, or null when it is missing, 0 or an instrument reading.
 */
export function formatCatalogMagnitude(star: { magnitude?: unknown; has_catalog_magnitude?: boolean | null }): string | null {
    if (star.has_catalog_magnitude !== true) return null;
    const magnitudeNumber = Number(star.magnitude);
    return Number.isFinite(magnitudeNumber) ? magnitudeNumber.toFixed(2) : null;
}

/**
 * Builds the second line of a list row: brightness and spectral type.
 *
 * @param summary A star summary from the backend list.
 * @returns For example "mag 7.48 · M2V" or "no catalog match", or an empty string when nothing is known.
 */
export function buildStarListSubtitle(summary: {
    id?: unknown;
    magnitude?: unknown;
    has_catalog_magnitude?: boolean | null;
    spectral_type?: unknown;
}): string {
    const parts: string[] = [];
    if (POSITION_ONLY_STAR_ID_PATTERN.test(String(summary.id ?? ''))) parts.push('no catalog match');
    const magnitudeText = formatCatalogMagnitude(summary);
    if (magnitudeText !== null) parts.push(`mag ${magnitudeText}`);
    const spectralType = typeof summary.spectral_type === 'string' ? summary.spectral_type.trim() : '';
    if (spectralType !== '' && spectralType !== 'Unknown') parts.push(spectralType);
    return parts.join(' · ');
}

/**
 * Formats a right ascension in decimal degrees as hours, minutes, and seconds.
 *
 * @param value The raw right ascension in degrees, a number or a numeric string.
 * @returns For example "0h 56' 43.3''", or an empty string when the value is not a number.
 */
export function formatRightAscensionSexagesimal(value: unknown): string {
    if (value === null || value === undefined || value === '') return '';
    const degrees = Number(value);
    if (!Number.isFinite(degrees)) return '';
    const totalHours = (((degrees / 15) % 24) + 24) % 24;
    const hours = Math.floor(totalHours);
    const totalMinutes = (totalHours - hours) * 60;
    const minutes = Math.floor(totalMinutes);
    const seconds = (totalMinutes - minutes) * 60;
    return `${hours}h ${minutes}' ${seconds.toFixed(1)}''`;
}

/**
 * Formats a declination in decimal degrees as degrees, arcminutes, and arcseconds.
 *
 * @param value The raw declination in degrees, a number or a numeric string.
 * @returns For example "+60° 42' 57.3''", or an empty string when the value is not a number.
 */
export function formatDeclinationSexagesimal(value: unknown): string {
    if (value === null || value === undefined || value === '') return '';
    const degrees = Number(value);
    if (!Number.isFinite(degrees)) return '';
    const sign = degrees < 0 ? '-' : '+';
    const absoluteDegrees = Math.abs(degrees);
    const wholeDegrees = Math.floor(absoluteDegrees);
    const totalArcminutes = (absoluteDegrees - wholeDegrees) * 60;
    const arcminutes = Math.floor(totalArcminutes);
    const arcseconds = (totalArcminutes - arcminutes) * 60;
    return `${sign}${wholeDegrees}° ${arcminutes}' ${arcseconds.toFixed(1)}''`;
}

/**
 * Describes the time between two timestamps in the largest sensible unit.
 *
 * @param firstTimestamp The earliest timestamp.
 * @param lastTimestamp The latest timestamp.
 * @returns For example "18 min", "2.5 h" or "3.2 d", or an empty string if either is invalid.
 */
export function formatTimeSpan(firstTimestamp: string, lastTimestamp: string): string {
    const spanMilliseconds = new Date(lastTimestamp).getTime() - new Date(firstTimestamp).getTime();
    if (!Number.isFinite(spanMilliseconds) || spanMilliseconds < 0) return '';
    const spanMinutes = spanMilliseconds / 60000;
    if (spanMinutes < 90) return `${Math.round(spanMinutes)} min`;
    const spanHours = spanMinutes / 60;
    if (spanHours < 48) return `${spanHours.toFixed(1)} h`;
    return `${(spanHours / 24).toFixed(1)} d`;
}

/**
 * Picks which of a star's light curve series to plot.
 *
 * Prefers magnitudes, then detrended flux, then normalized flux, then raw
 * flux. A series is skipped when its length does not match the number of
 * timestamps, since its points could not be paired with times.
 * Normalized and detrended values are the star's flux divided by a
 * per-frame reference flux, so they are ratios without units; raw flux is
 * in ADU (the camera's counting unit).
 *
 * @param photometry The star's photometry, if any.
 * @returns The chosen values and axis title; empty values when nothing can be plotted.
 */
export function selectLightCurveSeries(photometry: StarPhotometryTransfer | null | undefined): LightCurveSeries {
    const timestampCount = photometry?.timestamps?.length ?? 0;
    const candidates: LightCurveSeries[] = [
        { values: photometry?.magnitudes ?? [], axisTitle: 'Magnitude', isMagnitude: true },
        {
            values: photometry?.fluxes_detrended ?? [],
            axisTitle: 'Relative flux (detrended)',
            isMagnitude: false,
        },
        {
            values: photometry?.fluxes_normalized ?? [],
            axisTitle: 'Relative flux',
            isMagnitude: false,
        },
        { values: photometry?.fluxes ?? [], axisTitle: 'Flux (ADU)', isMagnitude: false },
    ];
    const usableSeries = candidates.find(
        (candidate) => candidate.values.length > 0 && candidate.values.length === timestampCount
    );
    return usableSeries ?? { values: [], axisTitle: 'Flux (ADU)', isMagnitude: false };
}

/** The brightness the backend prepared for plotting. A backend that was not restarted yet sends neither. */
interface PreparedBrightness {
    brightness_magnitudes?: (number | null)[];
    brightness_kind?: 'gaia_g' | 'night_change' | null;
}

/** The axis title of each kind of prepared brightness. */
const BRIGHTNESS_TITLES = {
    gaia_g: 'Brightness (Gaia G, mag)',
    night_change: 'Change from the night\'s median (mag)',
};

/**
 * Gives the light curve both brightness plots draw, without the saturated points and those with no value.
 * It is the brightness the backend prepared, else the series of `selectLightCurveSeries`.
 *
 * @param photometry The star's photometry, if any.
 * @returns The series, with the timestamp of each value. `isNightChange` is true when each value is measured
 *   from its own night's median, so nights cannot be compared.
 */
export function plottedLightCurve(
    photometry: StarPhotometryTransfer | null | undefined
): LightCurveSeries & { timestamps: string[]; isNightChange: boolean } {
    const prepared = photometry as PreparedBrightness | null | undefined;
    const kind = prepared?.brightness_kind;
    // A kind of null says there is nothing to draw; a missing one says the backend does not prepare it yet.
    const series: LightCurveSeries = kind === undefined ? selectLightCurveSeries(photometry) : {
        values: (kind ? prepared?.brightness_magnitudes ?? [] : []) as number[],
        axisTitle: kind ? BRIGHTNESS_TITLES[kind] : '',
        isMagnitude: true,
    };
    const saturated = photometry?.is_saturated ?? [];
    const kept = (photometry?.timestamps ?? []).map((_, index) => index)
        .filter((index) => !saturated[index] && Number.isFinite(series.values[index]));
    return {
        ...series,
        isNightChange: kind === 'night_change',
        timestamps: kept.map((index) => (photometry?.timestamps as string[])[index]),
        values: kept.map((index) => series.values[index]),
    };
}

/** How a spectrum's measured type should be shown. */
export interface ClassificationDescription {
    /** Badge text, for example "Spectrum: K (92% likely)". */
    badgeText: string;
    /** Longer hover text. */
    hoverText: string;
    /** The class letter, with "e" when emission lines were found, for example "K" or "Be". */
    spectralClass: string;
    /** How likely it is that the class letter is right, for example "92%", or null when not given. */
    probabilityText: string | null;
    /** The 68% range of the type, for example "G to K", or null when not given. */
    rangeText: string | null;
}

/**
 * Formats the 68% range of a measured spectral type.
 *
 * @param range The two types that bound the range, earlier type first, or null.
 * @returns For example "G to K", or just "K" when both ends are the same class; null when there is no range.
 */
export function formatSpectralTypeRange(range: readonly string[] | null | undefined): string | null {
    if (!range || range.length < 2) return null;
    const early = measuredSpectralClass(range[0]) || range[0];
    const late = measuredSpectralClass(range[1]) || range[1];
    if (!early || !late) return null;
    return early === late ? early : `${early} to ${late}`;
}

/**
 * Words the second line of a star-list row: the star's class and how sure that class is.
 *
 * An emission-line star (type "Be", "Ae") has a measured class but no probability by design, because its
 * type comes from the line pattern, not the continuum fit.
 *
 * @param spectralClass The class letter our own spectrum gave, or empty when none.
 * @param probability The class probability from 0 to 1, or null/undefined when there is none.
 * @param isEmission True for an emission-line star.
 * @returns "B · 92% likely", "B · emission-line star", "B", or "not yet classified" when there is no class.
 */
export function formatClassSubtitle(
    spectralClass: string | null | undefined,
    probability: number | null | undefined,
    isEmission: boolean | undefined,
): string {
    const letter = (spectralClass ?? '').trim();
    if (letter === '') return 'not yet classified';
    if (typeof probability === 'number' && Number.isFinite(probability)) {
        return `${letter} · ${Math.round(probability * 100)}% likely`;
    }
    return isEmission ? `${letter} · emission-line star` : letter;
}

/**
 * Describes the type the library measured from a star's own spectrum.
 *
 * The classifier compares the spectrum's shape with reference spectra. It gives the type, the 68% range of the
 * type and how likely the class letter is to be right. This only words those values.
 *
 * @param spectroscopy The star's spectroscopy result.
 * @returns The description, or null when no type was determined.
 */
export function describeClassification(
    spectroscopy: StarSpectroscopyTransfer | null | undefined
): ClassificationDescription | null {
    const measuredType = spectroscopy?.self_determined_spectral_type;
    if (!measuredType || measuredType === 'Unknown') return null;
    const spectralClass = measuredSpectralClass(measuredType);
    const probability = spectroscopy?.class_probability;
    const hasProbability = typeof probability === 'number' && Number.isFinite(probability);
    const rangeText = formatSpectralTypeRange(spectroscopy?.spectral_type_range);
    const parts = [
        "A comparison of this spectrum's shape with reference spectra, not a measurement of the star.",
        rangeText ? `The type is within ${rangeText} (68% range).` : '',
    ].filter((part) => part !== '');
    return {
        badgeText: `Spectrum: ${spectralClass}${hasProbability ? ` (${Math.round(probability * 100)}% likely)` : ''}`,
        hoverText: parts.join(' '),
        spectralClass,
        probabilityText: hasProbability ? `${Math.round(probability * 100)}%` : null,
        rangeText,
    };
}

/** The catalog spectral classes the spectral-class browser shows, and R/N's fold into C. Mirrors SPECTRAL_CLASS_LABELS/SPECTRAL_CLASS_ALIASES in astrometricslib/pipelines/shared/star_analysis.py. */
const KNOWN_SPECTRAL_CLASSES = new Set(['O', 'B', 'A', 'F', 'G', 'K', 'M', 'C', 'W']);
const SPECTRAL_CLASS_ALIASES: Record<string, string> = { R: 'C', N: 'C' };

/**
 * Reduces a catalog spectral type string to its primary class letter, the
 * same way the backend's `spectral_class_letter` does, so the Planetarium
 * can filter its rendered star field to match a chosen spectral-class
 * browser selection without a round trip. This is a copy of that rule:
 * `spectral_class_letter` in `astrometricslib/pipelines/shared/star_analysis.py`
 * owns it, so change both together.
 *
 * @param spectralType The star's catalog spectral type, e.g. "G2V".
 * @returns The class letter (e.g. "G", "R2" -> "C"), or an empty string when the type is empty, "Unknown", or not one of the classes the browser shows.
 */
export function spectralClassLetter(spectralType: string | null | undefined): string {
    const trimmed = (spectralType ?? '').trim();
    if (!trimmed || trimmed.toLowerCase() === 'unknown') return '';
    const letter = trimmed[0].toUpperCase();
    if (!/[A-Z]/.test(letter)) return '';
    const resolved = SPECTRAL_CLASS_ALIASES[letter] ?? letter;
    return KNOWN_SPECTRAL_CLASSES.has(resolved) ? resolved : '';
}

/**
 * Reduces a spectral type this library measured to the form it reports: the
 * class letter, plus "e" when the star shows emission lines. The slitless
 * spectrograph cannot measure the number after the letter, so it is never
 * shown. Old records that still store a full type such as "A3V" show as "A".
 * This is for measured types only; a catalog type such as "B0.5IVpe" is
 * shown as the catalog gives it.
 *
 * @param spectralType A measured type, e.g. "A3V" or "Be".
 * @returns For example "A" or "Be", or an empty string when no O/B/A/F/G/K/M letter is found.
 */
export function measuredSpectralClass(spectralType: string | null | undefined): string {
    const trimmed = (spectralType ?? '').trim();
    const classLetter = /[OBAFGKM]/.exec(trimmed)?.[0] ?? '';
    if (!classLetter) return '';
    return /^[OBAFGKM]e/.test(trimmed) ? `${classLetter}e` : classLetter;
}

/** A small labelled chip in the star summary header. */
export interface StarBadge {
    /** The words on the chip. */
    text: string;
    /** A sentence for the chip's tooltip. */
    title: string;
    /** How the chip is coloured: a catalog value, a measured value, a caution, an unknown, or a finding. */
    tone: 'catalog' | 'measured' | 'caution' | 'neutral' | 'pattern';
}

/**
 * Builds the chips that say what type of star this is.
 *
 * The catalog type and the type matched from the star's own spectrum are two answers to one question,
 * so they are only shown as two chips when each says something. When neither is known there is a
 * single "Type: unknown" chip.
 *
 * @param catalogSpectralType The catalog's spectral type, if any.
 * @param spectroscopy The star's spectroscopy result.
 * @returns One or two chips.
 */
export function describeStarTypeBadges(
    catalogSpectralType: string | null | undefined,
    spectroscopy: StarSpectroscopyTransfer | null | undefined
): StarBadge[] {
    const catalogType = (catalogSpectralType ?? '').trim();
    const catalogKnown = catalogType !== '' && catalogType !== 'Unknown';
    const classification = describeClassification(spectroscopy);

    const badges: StarBadge[] = [];
    if (catalogKnown) {
        badges.push({ text: `Catalog: ${catalogType}`, title: 'Spectral type from a catalog lookup.', tone: 'catalog' });
    }
    if (classification !== null) {
        badges.push({
            text: classification.badgeText,
            title: classification.hoverText,
            tone: 'measured',
        });
    }
    if (badges.length === 0) {
        badges.push({
            text: 'Type: unknown',
            title: 'The catalog has no type, and this star has no classified spectrum.',
            tone: 'neutral',
        });
    }
    return badges;
}

/**
 * Builds the chip for a star a catalog lists as variable: the AAVSO variable star index (VSX) gives it a
 * kind of variability, or Gaia flags it.
 *
 * @param star The star record.
 * @returns One chip, or none.
 */
export function describeVariableBadges(star: {
    vsx_variability_type?: string | null;
    gaia_variable_flag?: string | null;
}): StarBadge[] {
    if (!star.vsx_variability_type?.trim() && star.gaia_variable_flag !== 'VARIABLE') return [];
    return [{ text: 'Variable', title: 'A catalog lists this star as variable.', tone: 'pattern' }];
}

/**
 * Builds the chips for a repeating brightness pattern the searches found.
 *
 * A chip appears only for a detected or possible pattern. Plain scatter in the measurements is not a
 * finding, since measurement noise causes most of it, so it gets no chip.
 *
 * @param photometry The star's photometry result.
 * @returns Zero, one or two chips: one for a smooth cycle and one for repeating dips.
 */
export function describePatternBadges(photometry: StarPhotometryTransfer | null | undefined): StarBadge[] {
    const badges: StarBadge[] = [];
    const scatterPercent =
        typeof photometry?.coefficient_of_variation === 'number' ? photometry.coefficient_of_variation * 100 : null;
    const scatterSentence = scatterPercent !== null ? ` Overall scatter in the measurements: ${scatterPercent.toFixed(1)}%.` : '';

    const periodogram = photometry?.periodogram;
    if (periodogram && isSignificantVerdict(periodogram.verdict)) {
        badges.push({
            text: `${periodogram.verdict === 'detected' ? 'Cycle' : 'Possible cycle'}: ${formatPeriod(periodogram.best_period_days)}`,
            title:
                'Brightness rises and falls regularly with this period. Chance that noise alone does this: ' +
                `${formatFalseAlarmProbability(periodogram.false_alarm_probability)}.${scatterSentence}`,
            tone: 'pattern',
        });
    }
    const transit = photometry?.transit_candidate;
    if (transit && isSignificantVerdict(transit.verdict)) {
        badges.push({
            text: `${transit.verdict === 'detected' ? 'Repeating dips' : 'Possible repeating dips'}: ${formatPeriod(transit.period_days)}`,
            title:
                'Brightness dips at regular intervals with this period. Chance that noise alone does this: ' +
                `${formatFalseAlarmProbability(transit.false_alarm_probability)}.${scatterSentence}`,
            tone: 'pattern',
        });
    }
    return badges;
}

/**
 * Says whether a search verdict means something about the star.
 * @param verdict The verdict text from a period, dip or feature test.
 * @returns True for "detected" and "possible".
 */
export function isSignificantVerdict(verdict: string | null | undefined): boolean {
    return verdict === 'detected' || verdict === 'possible';
}

/**
 * Formats a chance of a false alarm for display.
 * @param probability A probability from 0 to 1.
 * @returns For example "0.5%", "12%", or "< 0.1%".
 */
export function formatFalseAlarmProbability(probability: number | null | undefined): string {
    if (probability === null || probability === undefined || !Number.isFinite(probability)) return 'n/a';
    if (probability < 0.001) return '< 0.1%';
    const percent = probability * 100;
    return percent < 10 ? `${percent.toFixed(1)}%` : `${Math.round(percent)}%`;
}

/**
 * Picks the features worth drawing on the spectrum: those detected or possible.
 * @param features Every tested line.
 * @returns The lines with a detected or possible verdict.
 */
export function significantFeatures(features: StarSpectralFeatureTransfer[] | null | undefined): StarSpectralFeatureTransfer[] {
    return (features ?? []).filter((feature) => isSignificantVerdict(feature.verdict));
}

/**
 * Drops the lines that could not be measured (their samples were blanked, or they sit in an air band).
 * The data stays stored; the Spectrum chart and the Stellar Analysis panel do not show these lines.
 * @param features Every tested line.
 * @returns The lines whose verdict is not "not_measurable".
 */
export function displayableFeatures(
    features: StarSpectralFeatureTransfer[] | null | undefined
): StarSpectralFeatureTransfer[] {
    return (features ?? []).filter((feature) => feature.verdict !== 'not_measurable');
}

/**
 * Lists the names of the lines that could not be measured, so labels can leave them out.
 * @param features Every tested line.
 * @returns The backend names of the "not_measurable" lines.
 */
export function notMeasurableFeatureNames(
    features: StarSpectralFeatureTransfer[] | null | undefined
): Set<string> {
    return new Set(
        (features ?? []).filter((feature) => feature.verdict === 'not_measurable').map((feature) => feature.name)
    );
}

/**
 * Gives the wavelength to draw a tested line at: where it was found, or else where it sits at rest.
 * @param feature The tested line.
 * @returns The wavelength in Angstroms.
 */
export function featureWavelength(feature: StarSpectralFeatureTransfer): number {
    return feature.measured_wavelength ?? feature.rest_wavelength ?? 0;
}


/**
 * Divides the tested lines into the absorption lines and bands (dips) and the emission lines (bumps).
 * @param features Every tested line.
 * @returns The dips and the bumps, each in the order given.
 */
export function groupFeaturesByKind(features: StarSpectralFeatureTransfer[] | null | undefined): {
    absorption: StarSpectralFeatureTransfer[];
    emission: StarSpectralFeatureTransfer[];
} {
    const all = features ?? [];
    return {
        absorption: all.filter((feature) => feature.line_type !== 'emission'),
        emission: all.filter((feature) => feature.line_type === 'emission'),
    };
}

/**
 * Formats a line's depth (or height, for an emission line) as a percentage.
 * @param feature The tested line.
 * @returns For example "12%", or "–" when there is no depth.
 */
export function formatFeatureDepth(feature: StarSpectralFeatureTransfer): string {
    if (feature.depth == null || !Number.isFinite(feature.depth)) return '–';
    return `${(feature.depth * 100).toFixed(0)}%`;
}

/**
 * Spreads horizontal labels over rows so that neighbors do not print on top of each other.
 *
 * Each label goes on the lowest row where it starts clear of the label already there. Widths are
 * estimated from the text length, because the real plot width is not known before it is drawn.
 * @param labels The labels, each with its position on the x axis (in the axis's own units) and its text.
 * @param axisSpan How much of the x axis the plot shows, in the axis's own units.
 * @param plotWidthPixels The plot's width, in pixels. Use a low estimate: a narrower plot only adds rows.
 * @param characterWidthPixels The width of one character of label text, in pixels.
 * @param gapPixels The clear space required between two labels on one row, in pixels.
 * @returns The row of each label, in the same order as `labels`; row 0 is the lowest.
 */
export function assignLabelRows(
    labels: ReadonlyArray<{ x: number; text: string }>,
    axisSpan: number,
    plotWidthPixels: number,
    characterWidthPixels: number,
    gapPixels: number
): number[] {
    const rows: number[] = new Array(labels.length).fill(0);
    const rightEdgeOfLastLabelInRow: number[] = [];
    const pixelsPerUnit = axisSpan > 0 ? plotWidthPixels / axisSpan : 0;
    // Left to right, so each label only has to clear the ones to its left.
    const leftToRight = labels.map((_, index) => index).sort((a, b) => labels[a].x - labels[b].x);
    for (const index of leftToRight) {
        const centerPixel = labels[index].x * pixelsPerUnit;
        const halfWidthPixels = (labels[index].text.length * characterWidthPixels) / 2;
        let row = 0;
        while (
            rightEdgeOfLastLabelInRow[row] !== undefined &&
            centerPixel - halfWidthPixels < rightEdgeOfLastLabelInRow[row] + gapPixels
        ) {
            row += 1;
        }
        rows[index] = row;
        rightEdgeOfLastLabelInRow[row] = centerPixel + halfWidthPixels;
    }
    return rows;
}


/** Short names for the absorption features the backend tests, keyed by the backend's full names. */
const FEATURE_SHORT_NAMES: Record<string, string> = {
    'Hydrogen Balmer series (H-alpha)': 'H-alpha',
    'Hydrogen Balmer series (H-beta)': 'H-beta',
    'Hydrogen Balmer series (H-gamma)': 'H-gamma',
    'Hydrogen Balmer series (H-delta)': 'H-delta',
    'Calcium II H & K': 'Ca H & K',
    'Magnesium b triplet': 'Mg b',
    'Sodium D doublet': 'Na D',
    'G band (CH)': 'G band',
    // Stored results keep the old name until spectroscopy is rerun.
    'CH and iron blend (G band)': 'G band',
    'Titanium oxide band (6231)': 'TiO 6231',
    // The five narrow bands of older results, kept until spectroscopy is rerun.
    'Titanium oxide band (4955)': 'TiO 4955',
    'Titanium oxide band (5167)': 'TiO 5167',
    'Titanium oxide band (5448)': 'TiO 5448',
    'Titanium oxide band (6159)': 'TiO 6159',
    'Titanium oxide band (7054)': 'TiO 7054',
};

/**
 * Shortens an absorption feature's name so it fits in a table cell or on a plot label.
 * @param featureName The backend's full feature name.
 * @returns The short name, or the text in trailing parentheses, or the full name when neither applies.
 */
export function shortFeatureName(featureName: string): string {
    const knownShortName = FEATURE_SHORT_NAMES[featureName];
    if (knownShortName) return knownShortName;
    const parenthesized = featureName.match(/\(([^)]+)\)\s*$/);
    return parenthesized ? parenthesized[1] : featureName;
}

/**
 * Plain names for the lines the backend tests, keyed by the backend's full names: the element first,
 * then the short label astronomers use. The absorption names come from the spectrum classifier and
 * the emission names from the glowing-gas line list.
 */
const FEATURE_PLAIN_NAMES: Record<string, string> = {
    'Hydrogen Balmer series (H-alpha)': 'Hydrogen (Hα)',
    'Hydrogen Balmer series (H-beta)': 'Hydrogen (Hβ)',
    'Hydrogen Balmer series (H-gamma)': 'Hydrogen (Hγ)',
    'Hydrogen Balmer series (H-delta)': 'Hydrogen (Hδ)',
    'Calcium II H & K': 'Calcium (H and K)',
    'Magnesium b triplet': 'Magnesium',
    'Sodium D doublet': 'Sodium',
    'G band (CH)': 'G band (CH molecule)',
    // Stored results keep the old name until spectroscopy is rerun.
    'CH and iron blend (G band)': 'G band (CH molecule)',
    'Titanium oxide band (6231)': 'Titanium oxide (6231 Å)',
    // The five narrow bands of older results, kept until spectroscopy is rerun.
    'Titanium oxide band (4955)': 'Titanium oxide (4955 Å)',
    'Titanium oxide band (5167)': 'Titanium oxide (5167 Å)',
    'Titanium oxide band (5448)': 'Titanium oxide (5448 Å)',
    'Titanium oxide band (6159)': 'Titanium oxide (6159 Å)',
    'Titanium oxide band (7054)': 'Titanium oxide (7054 Å)',
    'He II 4686': 'Ionized helium',
    'H-beta': 'Hydrogen (Hβ)',
    'H-alpha': 'Hydrogen (Hα)',
    '[O III] 4959+5007': 'Oxygen ([O III])',
    'He I 5876': 'Helium',
    '[O I] 6300': 'Oxygen ([O I])',
    'H-alpha + [N II]': 'Hydrogen and nitrogen (Hα + [N II])',
    '[S II] 6717+6731': 'Sulfur ([S II])',
    '[Ar III] 7136': 'Argon ([Ar III])',
};

/**
 * Gives a tested line a plain name a reader without a chemistry background can follow.
 * @param featureName The backend's full feature name.
 * @returns For example "Hydrogen (Hα)" or "Sodium", or the short name when the line has no plain name here.
 */
export function plainFeatureName(featureName: string): string {
    return FEATURE_PLAIN_NAMES[featureName] ?? shortFeatureName(featureName);
}

/**
 * Builds the label of a line: its plain name, then the plain names of the lines the spectrum cannot
 * tell it from, whether or not those lines are drawn.
 * @param featureName The backend's full name of the line.
 * @param blendedWith The names of the blended lines joined with ", ", or null or empty when there are none.
 * @param hiddenNames Backend names of lines that are not shown (not measurable); they are left out of the label.
 * @returns For example "Helium / Sodium"; repeated names and the line's own name are left out.
 */
export function featureLabelWithPartners(
    featureName: string,
    blendedWith: string | null | undefined,
    hiddenNames: ReadonlySet<string> = new Set()
): string {
    const ownName = plainFeatureName(featureName);
    const partnerNames = (blendedWith ?? '')
        .split(',')
        .map((partner) => partner.trim())
        .filter((partner) => partner.length > 0 && !hiddenNames.has(partner))
        .map((partner) => plainFeatureName(partner));
    const otherNames = [...new Set(partnerNames)].filter((name) => name !== ownName);
    return [ownName, ...otherNames].join(' / ');
}

/**
 * Formats a period in the unit that reads best: minutes, hours or days.
 * @param periodDays The period in days.
 * @returns For example "4.5 min", "6.0 h" or "2.35 d", or "n/a" when the period is not a positive number.
 */
export function formatPeriod(periodDays: number | null | undefined): string {
    if (periodDays === null || periodDays === undefined || !Number.isFinite(periodDays) || periodDays <= 0) return 'n/a';
    const periodMinutes = periodDays * 1440;
    if (periodMinutes < 90) return `${periodMinutes.toFixed(1)} min`;
    if (periodDays < 2) return `${(periodDays * 24).toFixed(1)} h`;
    return `${periodDays.toFixed(2)} d`;
}


/** The text shown in place of a value that was not measured. */
export const MISSING_VALUE_TEXT = '–';

/**
 * Tells whether a value is a real number that can be shown.
 * @param value Any value.
 * @returns True for a finite number.
 */
function isShownNumber(value: unknown): value is number {
    return typeof value === 'number' && Number.isFinite(value);
}

/**
 * Formats a catalog spectral type, such as SIMBAD's, as the catalog gives it.
 * @param spectralType The catalog type, or "Unknown" or empty when the catalog has none.
 * @returns The type, or "–" when the catalog has none.
 */
export function formatCatalogSpectralType(spectralType: string | null | undefined): string {
    const trimmed = (spectralType ?? '').trim();
    return trimmed && trimmed.toLowerCase() !== 'unknown' ? trimmed : MISSING_VALUE_TEXT;
}

/**
 * Says how a spectral feature's line is drawn on the Spectrum chart.
 *
 * A detected feature is solid. A possible feature is dashed when the star's best-fit reference spectrum
 * shows it too, and dotted when the reference does not, or when the star has no type. Any other verdict
 * is dotted (the chart does not draw lines that cannot be measured). The type never hides or renames a feature.
 *
 * @param {{ verdict: string, expectedByBestFit?: boolean | null }} feature - The feature row.
 * @returns {'solid' | 'dash' | 'dot'} The Plotly line style.
 */
export function featureLineDash(feature: { verdict: string; expected_by_best_fit?: boolean | null }): 'solid' | 'dash' | 'dot' {
    if (feature.verdict === 'detected') {
        return 'solid';
    }
    return feature.verdict === 'possible' && feature.expected_by_best_fit === true ? 'dash' : 'dot';
}
