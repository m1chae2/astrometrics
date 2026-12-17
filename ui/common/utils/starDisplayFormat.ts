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
export function formatCatalogMagnitude(star: { magnitude?: unknown; hasCatalogMagnitude?: boolean | null }): string | null {
    if (star.hasCatalogMagnitude !== true) return null;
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
    hasCatalogMagnitude?: boolean | null;
    spectralType?: unknown;
}): string {
    const parts: string[] = [];
    if (POSITION_ONLY_STAR_ID_PATTERN.test(String(summary.id ?? ''))) parts.push('no catalog match');
    const magnitudeText = formatCatalogMagnitude(summary);
    if (magnitudeText !== null) parts.push(`mag ${magnitudeText}`);
    const spectralType = typeof summary.spectralType === 'string' ? summary.spectralType.trim() : '';
    if (spectralType !== '' && spectralType !== 'Unknown') parts.push(spectralType);
    return parts.join(' · ');
}

/**
 * Formats a coordinate in degrees with a fixed number of decimals.
 *
 * @param value The raw coordinate, a number or a numeric string.
 * @param fractionDigits Decimal places to keep. Five is about 0.04 arcseconds.
 * @returns The formatted text, or an empty string when the value is not a number.
 */
export function formatCoordinateDegrees(value: unknown, fractionDigits: number = 5): string {
    if (value === null || value === undefined || value === '') return '';
    const coordinate = Number(value);
    return Number.isFinite(coordinate) ? coordinate.toFixed(fractionDigits) : '';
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
 * Describes how long a set of measurements took, whatever order the timestamps are stored in.
 *
 * A stored light curve is not always in time order (for example after two runs were combined), so
 * the first and last entries are not necessarily the earliest and latest.
 *
 * @param timestamps The measurement times, in any order.
 * @returns For example "22 min", or an empty string with fewer than two valid timestamps.
 */
export function formatTimestampsSpan(timestamps: ReadonlyArray<string>): string {
    const times = timestamps.map((timestamp) => new Date(timestamp).getTime()).filter(Number.isFinite);
    if (times.length < 2) return '';
    return formatTimeSpan(new Date(Math.min(...times)).toISOString(), new Date(Math.max(...times)).toISOString());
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
            values: photometry?.fluxesDetrended ?? [],
            axisTitle: 'Relative flux (detrended)',
            isMagnitude: false,
        },
        {
            values: photometry?.fluxesNormalized ?? [],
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
    /** True when the library found the measured type too far from the catalog type. */
    differsFromCatalog: boolean;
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
 * Formats how likely a measured spectral class is to be right.
 *
 * @param probability The class probability from 0 to 1, or null/undefined when not measured.
 * @returns For example "92% likely", or "not yet classified" when there is none.
 */
export function formatClassProbability(probability: number | null | undefined): string {
    if (probability === null || probability === undefined || !Number.isFinite(probability)) {
        return 'not yet classified';
    }
    return `${Math.round(probability * 100)}% likely`;
}

/**
 * Describes the type the library measured from a star's own spectrum.
 *
 * The classifier compares the spectrum's shape with reference spectra. It gives the type, the 68% range of the
 * type and how likely the class letter is to be right. The library decides whether the type is far from the
 * catalog type, through its catalog comparison. This only words those values.
 *
 * @param spectroscopy The star's spectroscopy result.
 * @param catalogSpectralType The star's catalog spectral type, if known, for the hover text.
 * @returns The description, or null when no type was determined.
 */
export function describeClassification(
    spectroscopy: StarSpectroscopyTransfer | null | undefined,
    catalogSpectralType: string | null | undefined
): ClassificationDescription | null {
    const measuredType = spectroscopy?.selfDeterminedSpectralType;
    if (!measuredType || measuredType === 'Unknown') return null;
    const spectralClass = measuredSpectralClass(measuredType);
    const probability = spectroscopy?.classProbability;
    const hasProbability = typeof probability === 'number' && Number.isFinite(probability);
    const rangeText = formatSpectralTypeRange(spectroscopy?.spectralTypeRange);
    const differsFromCatalog = !!spectroscopy?.catalogComparison?.spectralTypeNote;
    const parts = [
        "A comparison of this spectrum's shape with reference spectra, not a measurement of the star.",
        rangeText ? `The type is within ${rangeText} (68% range).` : '',
        differsFromCatalog ? `It differs from the catalog type (${catalogSpectralType}).` : '',
    ].filter((part) => part !== '');
    return {
        badgeText: `Spectrum: ${spectralClass}${hasProbability ? ` (${Math.round(probability * 100)}% likely)` : ''}`,
        hoverText: parts.join(' '),
        spectralClass,
        probabilityText: hasProbability ? `${Math.round(probability * 100)}%` : null,
        rangeText,
        differsFromCatalog,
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
    const classification = describeClassification(spectroscopy, catalogSpectralType);

    const badges: StarBadge[] = [];
    if (catalogKnown) {
        badges.push({ text: `Catalog: ${catalogType}`, title: 'Spectral type from a catalog lookup.', tone: 'catalog' });
    }
    if (classification !== null) {
        badges.push({
            text: `${classification.badgeText}${classification.differsFromCatalog ? ' · differs from catalog' : ''}`,
            title: classification.hoverText,
            tone: classification.differsFromCatalog ? 'caution' : 'measured',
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
        typeof photometry?.coefficientOfVariation === 'number' ? photometry.coefficientOfVariation * 100 : null;
    const scatterSentence = scatterPercent !== null ? ` Overall scatter in the measurements: ${scatterPercent.toFixed(1)}%.` : '';

    const periodogram = photometry?.periodogram;
    if (periodogram && isSignificantVerdict(periodogram.verdict)) {
        badges.push({
            text: `${periodogram.verdict === 'detected' ? 'Cycle' : 'Possible cycle'}: ${formatPeriod(periodogram.bestPeriodDays)}`,
            title:
                'Brightness rises and falls regularly with this period. Chance that noise alone does this: ' +
                `${formatFalseAlarmProbability(periodogram.falseAlarmProbability)}.${scatterSentence}`,
            tone: 'pattern',
        });
    }
    const transit = photometry?.transitCandidate;
    if (transit && isSignificantVerdict(transit.verdict)) {
        badges.push({
            text: `${transit.verdict === 'detected' ? 'Repeating dips' : 'Possible repeating dips'}: ${formatPeriod(transit.periodDays)}`,
            title:
                'Brightness dips at regular intervals with this period. Chance that noise alone does this: ' +
                `${formatFalseAlarmProbability(transit.falseAlarmProbability)}.${scatterSentence}`,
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
 * Picks the lines whose depth could not be measured but which were found at a place on the spectrum
 * (for example a dip that belongs to a molecular band).
 * @param features Every tested line.
 * @returns The "not_measurable" lines with a measured wavelength.
 */
export function unmeasuredFeaturesWithPlace(
    features: StarSpectralFeatureTransfer[] | null | undefined
): StarSpectralFeatureTransfer[] {
    return (features ?? []).filter(
        (feature) => feature.verdict === 'not_measurable' && feature.measuredWavelength != null
    );
}

/**
 * Gives the wavelength to draw a tested line at: where it was found, or else where it sits at rest.
 * @param feature The tested line.
 * @returns The wavelength in Angstroms.
 */
export function featureWavelength(feature: StarSpectralFeatureTransfer): number {
    return feature.measuredWavelength ?? feature.restWavelength ?? 0;
}


/** A short name for a feature's verdict, and a plain-language explanation of what it means. */
export interface FeatureVerdictDescription {
    /** The word shown in the table. */
    label: string;
    /** A sentence for a tooltip. Empty for a verdict this code does not know. */
    explanation: string;
}

/**
 * Says in plain words what a tested line's verdict means.
 * @param verdict The line's verdict from the backend.
 * @returns The table label and a tooltip sentence.
 */
export function describeFeatureVerdict(verdict: string | null | undefined): FeatureVerdictDescription {
    switch (verdict) {
        case 'detected':
            return {
                label: 'Detected',
                explanation: 'Noise alone would very rarely make a feature this strong. Very likely real.',
            };
        case 'possible':
            return {
                label: 'Possible',
                explanation: 'Noise alone could make a feature this strong now and then. Probably real, but not certain.',
            };
        case 'not_measurable':
            return {
                label: 'Not measurable',
                explanation:
                    'No depth can be measured here: the spectrum next to the line is too faint or noisy, the depth falls outside 0 to 100%, or the dip belongs to a molecular band.',
            };
        case 'nebula_light':
            return {
                label: 'Nebula light',
                explanation:
                    'The glowing gas of the sky shows this line too, so it is not counted as the star\'s own.',
            };
        case 'not_seen':
            return {
                label: 'Not seen',
                explanation: 'Nothing worth reporting here. In a noisy spectrum that does not prove the element is absent.',
            };
        default:
            return { label: verdict ?? '', explanation: '' };
    }
}

/** What a period or dip search reports when it found nothing convincing. */
export interface MissingPatternDescription {
    /** A few words for the row's value, such as "None found". */
    value: string;
    /** The details, for a tooltip. */
    explanation: string;
}

/**
 * Describes a period or dip search that did not find a significant pattern.
 * @param result The search result: its verdict, note, false-alarm probability and searched period range.
 * @param patternName What the search looks for, worded to follow "The strongest", such as "cycle".
 * @returns A short value for the row and the details for its tooltip.
 */
export function describeMissingPattern(
    result: {
        verdict?: string;
        note?: string;
        falseAlarmProbability?: number;
        searchedMinPeriodDays?: number | null;
        searchedMaxPeriodDays?: number | null;
    },
    patternName: string
): MissingPatternDescription {
    if (result.verdict === 'insufficient_data') {
        return { value: 'Not enough data', explanation: result.note ?? '' };
    }
    const sentences = [
        `The strongest ${patternName} would appear by chance ${formatFalseAlarmProbability(result.falseAlarmProbability)} of the time.`,
    ];
    if (result.searchedMinPeriodDays != null && result.searchedMaxPeriodDays != null) {
        const minimumMinutes = (Number(result.searchedMinPeriodDays) * 1440).toFixed(0);
        const maximumMinutes = (Number(result.searchedMaxPeriodDays) * 1440).toFixed(0);
        sentences.push(`Searched periods from ${minimumMinutes} min to ${maximumMinutes} min.`);
    }
    if (result.note) sentences.push(result.note);
    return { value: 'None found', explanation: sentences.join(' ') };
}

/**
 * Whether a line's measured depth says something about the star. For a line the test found
 * nothing at, the depth is only the deepest wiggle in the search window, which is mostly noise.
 * @param verdict The line's verdict.
 * @returns True for detected and possible lines.
 */
export function isDepthMeaningful(verdict: string | null | undefined): boolean {
    return verdict === 'detected' || verdict === 'possible';
}

/** How the feature table divides the tested lines. */
export interface FeatureTableSplit {
    /** Lines worth a row of their own: detected, possible, not measurable and nebula light. */
    shown: StarSpectralFeatureTransfer[];
    /** Lines the test found nothing at. */
    hidden: StarSpectralFeatureTransfer[];
    /** A short description of `hidden`, such as "2 tested, nothing found". Empty when nothing is hidden. */
    hiddenSummary: string;
}

/**
 * Divides the tested lines into those the table shows and those it folds away.
 * @param features Every tested line of one kind (dips or bumps).
 * @returns The lines to show, the lines to fold away, and a description of the folded ones.
 */
export function splitFeaturesForTable(features: StarSpectralFeatureTransfer[] | null | undefined): FeatureTableSplit {
    const all = features ?? [];
    const shown = all.filter((feature) => feature.verdict !== 'not_seen');
    const hidden = all.filter((feature) => feature.verdict === 'not_seen');
    return {
        shown,
        hidden,
        hiddenSummary: hidden.length > 0 ? `${hidden.length} tested, nothing found` : '',
    };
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
        absorption: all.filter((feature) => feature.lineType !== 'emission'),
        emission: all.filter((feature) => feature.lineType === 'emission'),
    };
}

/**
 * Formats a line's depth with the 68% range of the depth.
 * @param feature The tested line.
 * @returns For example "12% (8–16%)", or "12%" when there is no range, or "–" when there is no depth.
 */
export function formatFeatureDepth(feature: StarSpectralFeatureTransfer): string {
    if (feature.depth == null || !Number.isFinite(feature.depth)) return '–';
    const depthText = `${(feature.depth * 100).toFixed(0)}%`;
    if (feature.depthLower == null || feature.depthUpper == null) return depthText;
    return `${depthText} (${(feature.depthLower * 100).toFixed(0)}–${(feature.depthUpper * 100).toFixed(0)}%)`;
}

/**
 * Formats a line's equivalent width: the width of continuum that holds the same area as the line.
 * @param feature The tested line.
 * @returns For example "3.2 ± 0.5 Å", or "–" when it was not measured.
 */
export function formatEquivalentWidth(feature: StarSpectralFeatureTransfer): string {
    if (feature.equivalentWidth == null || !Number.isFinite(feature.equivalentWidth)) return '–';
    const widthText = feature.equivalentWidth.toFixed(1);
    return feature.equivalentWidthErr == null
        ? `${widthText} Å`
        : `${widthText} ± ${feature.equivalentWidthErr.toFixed(1)} Å`;
}

/**
 * Formats how far a line stands above its error bar.
 * @param feature The tested line.
 * @returns For example "3.4σ", or "–" when it was not measured.
 */
export function formatFeatureSignificance(feature: StarSpectralFeatureTransfer): string {
    if (feature.significance == null || !Number.isFinite(feature.significance)) return '–';
    return `${feature.significance.toFixed(1)}σ`;
}

/**
 * Formats the chance that noise alone gives a line this strong.
 * @param feature The tested line.
 * @returns For example "0.5%", "< 0.1%", or "–" when the line has no p-value.
 */
export function formatFeaturePValue(feature: StarSpectralFeatureTransfer): string {
    if (feature.pValue == null || !Number.isFinite(feature.pValue)) return '–';
    return formatFalseAlarmProbability(feature.pValue);
}

/**
 * Combines a line's verdict with its supporting numbers into one hover sentence.
 * @param feature The tested line.
 * @returns The verdict label for the cell and a detail sentence for its tooltip.
 */
export function describeFeatureDetail(feature: StarSpectralFeatureTransfer): FeatureVerdictDescription {
    const verdictDescription = describeFeatureVerdict(feature.verdict);
    const stats = [
        isDepthMeaningful(feature.verdict) && feature.depth != null ? `depth ${formatFeatureDepth(feature)}` : '',
        isDepthMeaningful(feature.verdict) && feature.significance != null
            ? formatFeatureSignificance(feature)
            : '',
        feature.pValue != null ? `chance of noise: ${formatFalseAlarmProbability(feature.pValue)}` : '',
        feature.blendedWith ? `shares the dip with ${feature.blendedWith}` : '',
    ]
        .filter((part) => part !== '')
        .join(', ');
    return {
        label: verdictDescription.label,
        explanation: [verdictDescription.explanation, stats ? `(${stats})` : ''].filter((part) => part !== '').join(' '),
    };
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
    'CH and iron blend (G band)': 'G band',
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
    'CH and iron blend (G band)': 'Carbon and iron (G band)',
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
 * Plain words for each star class letter, from hottest (O) to coolest (M). The class letter
 * mostly tells the temperature of the star's surface, which sets its color.
 */
const SPECTRAL_CLASS_WORDS: Record<string, string> = {
    O: 'A very hot blue star',
    B: 'A hot blue-white star',
    A: 'A hot white star',
    F: 'A yellow-white star',
    G: 'A yellow star like the Sun',
    K: 'A cool orange star',
    M: 'A cool red star',
};

/**
 * Describes a measured star class in plain words.
 * @param spectralClass The measured class, a letter with "e" when bright emission lines were found, such as "K" or "Be".
 * @returns For example "A cool orange star (class K)" or "A hot blue-white star with bright lines (class Be)",
 *     or an empty string when the class is not one of O, B, A, F, G, K and M.
 */
export function describeSpectralClassInWords(spectralClass: string): string {
    const words = SPECTRAL_CLASS_WORDS[spectralClass.charAt(0)];
    if (!words) return '';
    const brightLines = spectralClass.endsWith('e') ? ' with bright lines' : '';
    return `${words}${brightLines} (class ${spectralClass})`;
}

/**
 * Writes a period in whole words for a sentence, such as "3.10 days".
 * @param periodDays The period in days.
 * @returns For example "45.0 minutes", "6.0 hours" or "3.10 days", or "n/a" when the period is not a positive number.
 */
export function formatPeriodInWords(periodDays: number | null | undefined): string {
    const text = formatPeriod(periodDays);
    if (text.endsWith(' min')) return text.replace(/ min$/, ' minutes');
    if (text.endsWith(' h')) return text.replace(/ h$/, ' hours');
    if (text.endsWith(' d')) return text.replace(/ d$/, ' days');
    return text;
}

/**
 * Turns a note from the library into a sentence: a capital first letter and a closing period.
 * @param text The note, such as "the sky beside the trail shows the same lines".
 * @returns The sentence, or an empty string for an empty note.
 */
export function asSentence(text: string | null | undefined): string {
    const trimmed = (text ?? '').trim();
    if (!trimmed) return '';
    const capitalized = trimmed.charAt(0).toUpperCase() + trimmed.slice(1);
    return /[.!?]$/.test(capitalized) ? capitalized : `${capitalized}.`;
}

/**
 * The largest false-discovery value at which a setup's brightness counts as changing. A copy of
 * `FALSE_DISCOVERY_LEVEL` in `astrometricslib/pipelines/photometry/processing/variability_indices.py`,
 * which owns the rule, so change both together.
 */
const FALSE_DISCOVERY_LEVEL = 0.01;

/** Whether a star's brightness changes, judged over its telescope setups. */
export type BrightnessChange = 'changes' | 'steady' | 'not_judged' | 'unknown';

/**
 * Says whether a star's brightness changes by more than the noise, using the library's rule for a
 * variable-star candidate: a score above 1 (it passes all three scatter tests) and a false-discovery
 * value below the library's level. The star counts as changing when any judged setup says so.
 * @param setups The star's variability result for each setup and filter.
 * @returns "changes" or "steady" when at least one setup was judged, "not_judged" when every setup
 *     has a reason it was not judged, and "unknown" when there are no setups.
 */
export function describeBrightnessChange(
    setups: ReadonlyArray<{ score?: number | null; qValue?: number | null; reason?: string | null }> | null | undefined
): BrightnessChange {
    const all = setups ?? [];
    if (all.length === 0) return 'unknown';
    const judged = all.filter(
        (setup) => !setup.reason && isShownNumber(setup.score) && isShownNumber(setup.qValue)
    );
    if (judged.length === 0) return 'not_judged';
    const changes = judged.some((setup) => (setup.score as number) > 1 && (setup.qValue as number) < FALSE_DISCOVERY_LEVEL);
    return changes ? 'changes' : 'steady';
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
 * Formats a wavelength in ångströms (1 Å is 0.1 nm).
 * @param wavelengthAngstrom The wavelength, or null when it was not measured.
 * @returns For example "6563 Å", or "–" when there is no wavelength.
 */
export function formatWavelength(wavelengthAngstrom: number | null | undefined): string {
    return isShownNumber(wavelengthAngstrom) ? `${wavelengthAngstrom.toFixed(0)} Å` : MISSING_VALUE_TEXT;
}

/**
 * Formats a reddening, E(B-V): how much dust between us and the star has reddened its light, in magnitudes.
 * @param reddening The reddening, or null when it was not measured.
 * @param lower The low end of its 68% range, if known.
 * @param upper The high end of its 68% range, if known.
 * @returns For example "0.12 mag (0.08–0.17)", "0.12 mag" with no range, or "–" when there is no value.
 */
export function formatReddening(
    reddening: number | null | undefined,
    lower?: number | null,
    upper?: number | null
): string {
    if (!isShownNumber(reddening)) return MISSING_VALUE_TEXT;
    const valueText = `${reddening.toFixed(2)} mag`;
    if (!isShownNumber(lower) || !isShownNumber(upper)) return valueText;
    return `${valueText} (${lower.toFixed(2)}–${upper.toFixed(2)})`;
}

/**
 * Formats a redshift: how far the lines moved toward longer wavelengths, as a fraction of their wavelength.
 * @param redshift The redshift, or null when it was not measured.
 * @param redshiftErr Its 1-sigma error bar, if known.
 * @returns For example "0.0158 ± 0.0004", or null when there is no redshift.
 */
export function formatRedshift(redshift: number | null | undefined, redshiftErr?: number | null): string | null {
    if (!isShownNumber(redshift)) return null;
    return isShownNumber(redshiftErr) ? `${redshift.toFixed(4)} ± ${redshiftErr.toFixed(4)}` : redshift.toFixed(4);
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
 * Lists the notes of the library's comparison of the spectrum with the catalog: a color, type or
 * giant-star difference worth knowing. The comparison is a check and does not change the type.
 * @param catalogComparison The spectrum's catalog comparison, or null.
 * @returns The non-empty notes, in the order color, type, giant star.
 */
export function catalogComparisonNotes(catalogComparison: Record<string, unknown> | null | undefined): string[] {
    if (!catalogComparison) return [];
    return ['colourNote', 'spectralTypeNote', 'luminosityClassNote']
        .map((key) => catalogComparison[key])
        .filter((note): note is string => typeof note === 'string' && note.trim() !== '');
}


/** How many other names the star card shows before the rest go behind "+N more". */
export const SHOWN_ALIAS_COUNT = 3;

/** The other names of a star, split into the few shown and the rest. */
export interface AliasList {
    /** The names to show, most familiar first. */
    shown: string[];
    /** The names behind "+N more". */
    hidden: string[];
}

/**
 * Picks which other names of a star to show.
 *
 * The library already lists them most familiar first. This drops a name that repeats the star's own name or an
 * earlier alias (ignoring case and extra spaces), and the "NAME " prefix SIMBAD puts before a proper name.
 *
 * @param aliases The other names, from the star's record.
 * @param starName The name the card already shows.
 * @returns The first few names, and the rest.
 */
export function describeAliases(aliases: readonly string[] | null | undefined, starName: string): AliasList {
    const normalize = (text: string): string => text.replace(/\s+/g, ' ').trim().toLowerCase();
    const seen = new Set<string>([normalize(formatStarDisplayName(starName))]);
    const names: string[] = [];
    for (const alias of aliases ?? []) {
        const cleaned = formatStarDisplayName(alias.replace(/\s+/g, ' '));
        const key = normalize(cleaned);
        if (key === '' || seen.has(key)) continue;
        seen.add(key);
        names.push(cleaned);
    }
    return { shown: names.slice(0, SHOWN_ALIAS_COUNT), hidden: names.slice(SHOWN_ALIAS_COUNT) };
}
