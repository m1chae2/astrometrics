/**
 * @fileoverview Tests for the shared star text-formatting helpers in
 * ui/common/utils/starDisplayFormat.ts.
 */

import { describe, expect, it } from 'vitest';
import {
    asSentence,
    describeBrightnessChange,
    describeSpectralClassInWords,
    formatPeriodInWords,
    plainFeatureName,
    buildStarListSubtitle,
    formatCatalogMagnitude,
    formatCoordinateDegrees,
    formatDeclinationSexagesimal,
    formatRightAscensionSexagesimal,
    formatClassProbability,
    formatStarListLabel,
    formatStarDisplayName,
    formatTimeSpan,
    selectLightCurveSeries,
    spectralClassLetter,
    measuredSpectralClass,
    catalogComparisonNotes,
    formatCatalogSpectralType,
    formatReddening,
    formatRedshift,
    formatWavelength,
} from '../utils/starDisplayFormat';

describe('formatStarListLabel', () => {
    it('keeps the last digits of a long catalog number so stars stay distinguishable', () => {
        expect(formatStarListLabel('Gaia DR3 1327617929278818176')).toBe('Gaia DR3 …818176');
        expect(formatStarListLabel('Gaia DR3 1327617929278818177')).not.toBe(
            formatStarListLabel('Gaia DR3 1327617929278818176')
        );
    });

    it('turns a position-only id into its sky position', () => {
        expect(formatStarListLabel('FIELD_J249.8348+35.5319')).toBe('249.83 +35.53');
        expect(formatStarListLabel('FIELD_J10.0007-39.5771')).toBe('10.00 -39.58');
    });

    it('leaves short and named stars alone', () => {
        expect(formatStarListLabel('HD 150679')).toBe('HD 150679');
        expect(formatStarListLabel('Vega')).toBe('Vega');
        expect(formatStarListLabel('TYC 3105-899-1')).toBe('TYC 3105-899-1');
    });
});

describe('formatCatalogMagnitude', () => {
    it('formats a magnitude the library marks as a catalog magnitude to two decimals', () => {
        expect(formatCatalogMagnitude({ magnitude: 7.479027271270752, hasCatalogMagnitude: true })).toBe('7.48');
        expect(formatCatalogMagnitude({ magnitude: 0.03, hasCatalogMagnitude: true })).toBe('0.03'); // Vega
    });

    it('shows nothing when the library says it is not a catalog magnitude', () => {
        expect(formatCatalogMagnitude({ magnitude: -16.38, hasCatalogMagnitude: false })).toBeNull();
        expect(formatCatalogMagnitude({ magnitude: 0, hasCatalogMagnitude: false })).toBeNull();
        expect(formatCatalogMagnitude({ magnitude: 7.48 })).toBeNull();
        expect(formatCatalogMagnitude({})).toBeNull();
    });
});

describe('buildStarListSubtitle', () => {
    it('joins the magnitude and spectral type', () => {
        expect(buildStarListSubtitle({ magnitude: 7.48, hasCatalogMagnitude: true, spectralType: 'M2V' })).toBe(
            'mag 7.48 · M2V'
        );
    });

    it('says when a star has no catalog match', () => {
        expect(
            buildStarListSubtitle({ id: 'FIELD_J10.0007+39.5771', magnitude: -16.4, hasCatalogMagnitude: false })
        ).toBe('no catalog match');
    });

    it('leaves out what is unknown', () => {
        expect(buildStarListSubtitle({ magnitude: -16.4, hasCatalogMagnitude: false, spectralType: 'Unknown' })).toBe('');
        expect(buildStarListSubtitle({ magnitude: 9, hasCatalogMagnitude: true, spectralType: '' })).toBe('mag 9.00');
    });
});

describe('formatCoordinateDegrees', () => {
    it('rounds to five decimals by default', () => {
        expect(formatCoordinateDegrees(249.83482477201062)).toBe('249.83482');
        expect(formatCoordinateDegrees('35.53198327407618')).toBe('35.53198');
    });

    it('returns an empty string for a value that is not a number', () => {
        expect(formatCoordinateDegrees(undefined)).toBe('');
        expect(formatCoordinateDegrees('abc')).toBe('');
    });
});

describe('formatRightAscensionSexagesimal', () => {
    it('converts decimal degrees to hours, minutes, and seconds', () => {
        expect(formatRightAscensionSexagesimal(14.18034)).toBe("0h 56' 43.3''");
    });

    it('returns an empty string for a value that is not a number', () => {
        expect(formatRightAscensionSexagesimal(undefined)).toBe('');
        expect(formatRightAscensionSexagesimal('abc')).toBe('');
    });
});

describe('formatDeclinationSexagesimal', () => {
    it('converts decimal degrees to degrees, arcminutes, and arcseconds', () => {
        expect(formatDeclinationSexagesimal(60.71593)).toBe("+60° 42' 57.3''");
        expect(formatDeclinationSexagesimal(-35.53198)).toBe("-35° 31' 55.1''");
    });

    it('returns an empty string for a value that is not a number', () => {
        expect(formatDeclinationSexagesimal(undefined)).toBe('');
        expect(formatDeclinationSexagesimal('abc')).toBe('');
    });
});

describe('formatClassProbability', () => {
    it('formats a probability as a percent', () => {
        expect(formatClassProbability(0.924)).toBe('92% likely');
    });

    it('says not yet classified when there is no probability', () => {
        expect(formatClassProbability(null)).toBe('not yet classified');
        expect(formatClassProbability(undefined)).toBe('not yet classified');
    });
});

describe('spectralClassLetter', () => {
    it('reduces a catalog type to its primary class letter', () => {
        expect(spectralClassLetter('G2V')).toBe('G');
        expect(spectralClassLetter('M0III')).toBe('M');
    });

    it('folds the classical carbon-star subclasses into C', () => {
        expect(spectralClassLetter('R5')).toBe('C');
        expect(spectralClassLetter('N3')).toBe('C');
        expect(spectralClassLetter('C6')).toBe('C');
    });

    it('returns empty for unknown, blank, or unsupported classes', () => {
        expect(spectralClassLetter('Unknown')).toBe('');
        expect(spectralClassLetter('')).toBe('');
        expect(spectralClassLetter(undefined)).toBe('');
        expect(spectralClassLetter('DA')).toBe(''); // white dwarf, not in the browser's set
        expect(spectralClassLetter('S5')).toBe('');
    });
});

describe('formatTimeSpan', () => {
    it('picks the largest sensible unit', () => {
        expect(formatTimeSpan('2026-05-24T04:46:00Z', '2026-05-24T05:04:00Z')).toBe('18 min');
        expect(formatTimeSpan('2026-05-24T00:00:00Z', '2026-05-24T05:00:00Z')).toBe('5.0 h');
        expect(formatTimeSpan('2026-05-20T00:00:00Z', '2026-05-24T00:00:00Z')).toBe('4.0 d');
    });
});

describe('selectLightCurveSeries', () => {
    const timestamps = ['2026-05-24T04:46:00Z', '2026-05-24T04:47:00Z'];

    it('prefers detrended flux over raw flux and labels it as a ratio', () => {
        const series = selectLightCurveSeries({
            timestamps,
            fluxes: [28000, 29000],
            fluxesNormalized: [17, 18],
            fluxesDetrended: [17.5, 17.6],
        });
        expect(series.values).toEqual([17.5, 17.6]);
        expect(series.axisTitle).toContain('Relative flux');
    });

    it('falls back to raw flux in ADU when a series does not match the timestamps', () => {
        const series = selectLightCurveSeries({
            timestamps,
            fluxes: [28000, 29000],
            fluxesDetrended: [17.5],
        });
        expect(series.values).toEqual([28000, 29000]);
        expect(series.axisTitle).toBe('Flux (ADU)');
    });

    it('marks magnitudes so the plot can put brighter at the top', () => {
        const series = selectLightCurveSeries({ timestamps, magnitudes: [10.1, 10.2], fluxes: [1, 2] });
        expect(series.isMagnitude).toBe(true);
    });

    it('returns no values when there is no photometry', () => {
        expect(selectLightCurveSeries(null).values).toEqual([]);
    });
});

/** A tested line as the backend sends it, with the given fields over the unmeasured defaults. */
function line(fields: Record<string, unknown>) {
    return {
        name: 'Hydrogen Balmer series (H-beta)',
        restWavelength: 4861,
        lineType: 'absorption',
        measuredWavelength: null,
        depth: null,
        depthLower: null,
        depthUpper: null,
        equivalentWidth: null,
        equivalentWidthErr: null,
        significance: null,
        pValue: null,
        verdict: 'not_seen',
        blendedWith: null,
        ...fields,
    } as never;
}

describe('spectral type and verdict helpers', () => {
    it('describes the measured type with its 68% range and class probability', async () => {
        const { describeClassification } = await import('../utils/starDisplayFormat');
        const description = describeClassification(
            {
                selfDeterminedSpectralType: 'A5',
                spectralTypeRange: ['A2', 'F0'],
                classProbability: 0.93,
            } as never,
            'A2'
        );
        expect(description?.badgeText).toBe('Spectrum: A (93% likely)');
        expect(description?.spectralClass).toBe('A');
        expect(description?.rangeText).toBe('A to F');
        expect(description?.probabilityText).toBe('93%');
        expect(description?.differsFromCatalog).toBe(false);
        expect(description?.hoverText).toContain('68% range');
    });

    it('shows one class for a range inside one class, and no range when none is given', async () => {
        const { describeClassification, formatSpectralTypeRange } = await import('../utils/starDisplayFormat');
        expect(formatSpectralTypeRange(['K1', 'K5'])).toBe('K');
        expect(formatSpectralTypeRange(null)).toBeNull();
        expect(formatSpectralTypeRange(['K1'])).toBeNull();
        const description = describeClassification({ selfDeterminedSpectralType: 'K2' } as never, 'K2');
        expect(description?.badgeText).toBe('Spectrum: K');
        expect(description?.rangeText).toBeNull();
        expect(description?.probabilityText).toBeNull();
    });

    it('says the type differs from the catalog when the library comparison names a reason', async () => {
        const { describeClassification } = await import('../utils/starDisplayFormat');
        const description = describeClassification(
            {
                selfDeterminedSpectralType: 'G0',
                catalogComparison: { spectralTypeNote: 'Five subtypes from the catalog type.' },
            } as never,
            'A2'
        );
        expect(description?.differsFromCatalog).toBe(true);
        expect(description?.hoverText).toContain('It differs from the catalog type (A2).');
    });

    it('describes nothing when no type was determined', async () => {
        const { describeClassification } = await import('../utils/starDisplayFormat');
        expect(describeClassification({ selfDeterminedSpectralType: 'Unknown' } as never, 'A2')).toBeNull();
        expect(describeClassification({ selfDeterminedSpectralType: '' } as never, 'A2')).toBeNull();
        expect(describeClassification(null, 'A2')).toBeNull();
    });

    it('treats only detected and possible verdicts as significant', async () => {
        const { isSignificantVerdict, significantFeatures } = await import('../utils/starDisplayFormat');
        expect(isSignificantVerdict('detected')).toBe(true);
        expect(isSignificantVerdict('possible')).toBe(true);
        expect(isSignificantVerdict('not_seen')).toBe(false);
        expect(isSignificantVerdict('not_measurable')).toBe(false);
        expect(isSignificantVerdict('nebula_light')).toBe(false);
        expect(isSignificantVerdict('insufficient_data')).toBe(false);
        expect(isSignificantVerdict('')).toBe(false);
        const features = [
            line({ name: 'H-alpha', verdict: 'detected' }),
            line({ name: 'H-beta', verdict: 'not_seen' }),
            line({ name: 'Na D', verdict: 'not_measurable' }),
        ];
        expect(significantFeatures(features).map((feature) => feature.name)).toEqual(['H-alpha']);
    });

    it('picks out a not-measurable dip that was found at a place, and no other', async () => {
        const { unmeasuredFeaturesWithPlace } = await import('../utils/starDisplayFormat');
        const features = [
            line({ name: 'H-beta', verdict: 'not_measurable', measuredWavelength: 4880 }),
            line({ name: 'Mg b', verdict: 'not_measurable' }),
            line({ name: 'H-alpha', verdict: 'detected', measuredWavelength: 6563 }),
        ];
        expect(unmeasuredFeaturesWithPlace(features).map((feature) => feature.name)).toEqual(['H-beta']);
        expect(unmeasuredFeaturesWithPlace(null)).toEqual([]);
    });

    it('draws a line where it was found, else where it sits at rest', async () => {
        const { featureWavelength } = await import('../utils/starDisplayFormat');
        expect(featureWavelength(line({ restWavelength: 6563, measuredWavelength: 6565 }))).toBe(6565);
        expect(featureWavelength(line({ restWavelength: 6563 }))).toBe(6563);
    });

    it('measures a span from the earliest and latest times, not the first and last entries', async () => {
        const { formatTimestampsSpan } = await import('../utils/starDisplayFormat');
        const inOrder = ['2026-05-24T05:50:00Z', '2026-05-24T06:00:00Z', '2026-05-24T06:12:00Z'];
        expect(formatTimestampsSpan(inOrder)).toBe('22 min');
        // A stored light curve can be out of order: here the last entry is earlier than the first.
        const outOfOrder = ['2026-05-24T06:12:00Z', '2026-05-24T05:50:00Z', '2026-05-24T06:10:00Z'];
        expect(formatTimestampsSpan(outOfOrder)).toBe('22 min');
        expect(formatTimestampsSpan(['2026-05-24T06:12:00Z'])).toBe('');
        expect(formatTimestampsSpan([])).toBe('');
        expect(formatTimestampsSpan(['not a date', '2026-05-24T06:12:00Z'])).toBe('');
        expect(formatTimestampsSpan(['2026-05-24T00:00:00Z', '2026-05-27T12:00:00Z'])).toBe('3.5 d');
    });

    it('describes each feature verdict in plain words', async () => {
        const { describeFeatureVerdict } = await import('../utils/starDisplayFormat');
        const verdicts = ['detected', 'possible', 'not_seen', 'not_measurable', 'nebula_light'];
        const labels = verdicts.map((verdict) => describeFeatureVerdict(verdict).label);
        expect(labels).toEqual(['Detected', 'Possible', 'Not seen', 'Not measurable', 'Nebula light']);
        expect(new Set(labels).size).toBe(verdicts.length);
        for (const verdict of verdicts) {
            expect(describeFeatureVerdict(verdict).explanation.length).toBeGreaterThan(20);
        }
        expect(describeFeatureVerdict('surprise')).toEqual({ label: 'surprise', explanation: '' });
        expect(describeFeatureVerdict(null)).toEqual({ label: '', explanation: '' });
    });

    it('describes a search that found no pattern, with the details for a tooltip', async () => {
        const { describeMissingPattern } = await import('../utils/starDisplayFormat');
        const found = describeMissingPattern(
            {
                verdict: 'not_detected',
                falseAlarmProbability: 0.056,
                searchedMinPeriodDays: 0.002,
                searchedMaxPeriodDays: 0.4,
            },
            'peak'
        );
        expect(found.value).toBe('None found');
        expect(found.explanation).toBe(
            'The strongest peak would appear by chance 5.6% of the time. Searched periods from 3 min to 576 min.'
        );

        const tooLittle = describeMissingPattern({ verdict: 'insufficient_data', note: 'Only 3 measurements.' }, 'peak');
        expect(tooLittle).toEqual({ value: 'Not enough data', explanation: 'Only 3 measurements.' });
        expect(describeMissingPattern({ verdict: 'insufficient_data' }, 'peak').explanation).toBe('');

        const withNote = describeMissingPattern(
            { verdict: 'not_detected', falseAlarmProbability: 0.5, note: 'Only one dip was seen.' },
            'repeating dip'
        );
        expect(withNote.explanation).toBe(
            'The strongest repeating dip would appear by chance 50% of the time. Only one dip was seen.'
        );
    });

    it('shows one chip when no type is known, and two only when each says something', async () => {
        const { describeStarTypeBadges } = await import('../utils/starDisplayFormat');
        const spectrum = { selfDeterminedSpectralType: 'B1', classProbability: 0.87 } as never;
        const disagreeingSpectrum = {
            selfDeterminedSpectralType: 'B1',
            classProbability: 0.87,
            catalogComparison: { spectralTypeNote: 'Far from the catalog type.' },
        } as never;

        // Neither the catalog nor the spectrum names a type: one grey chip.
        const unknown = describeStarTypeBadges('Unknown', { selfDeterminedSpectralType: '' } as never);
        expect(unknown.map((badge) => badge.text)).toEqual(['Type: unknown']);
        expect(unknown[0].tone).toBe('neutral');
        expect(describeStarTypeBadges('', null).map((badge) => badge.text)).toEqual(['Type: unknown']);

        // Only the spectrum names a type.
        expect(describeStarTypeBadges('Unknown', spectrum).map((badge) => badge.text)).toEqual([
            'Spectrum: B (87% likely)',
        ]);

        // Only the catalog has a type and there is no spectrum: one chip.
        expect(describeStarTypeBadges('K2', null).map((badge) => badge.text)).toEqual(['Catalog: K2']);

        // Both name a type, and the library says they disagree: the measured one is a caution.
        const disagreeing = describeStarTypeBadges('K2', disagreeingSpectrum);
        expect(disagreeing.map((badge) => badge.text)).toEqual([
            'Catalog: K2',
            'Spectrum: B (87% likely) · differs from catalog',
        ]);
        expect(disagreeing[1].tone).toBe('caution');

        // Both agree.
        const agreeing = describeStarTypeBadges('B2', spectrum);
        expect(agreeing[1].tone).toBe('measured');
    });

    it('shows a pattern chip only for a detected or possible pattern', async () => {
        const { describePatternBadges } = await import('../utils/starDisplayFormat');
        expect(describePatternBadges(null)).toEqual([]);
        expect(
            describePatternBadges({
                coefficientOfVariation: 0.19,
                periodogram: { verdict: 'not_detected', bestPeriodDays: 0.1, falseAlarmProbability: 0.5 },
                transitCandidate: { verdict: 'insufficient_data' },
            } as never)
        ).toEqual([]);

        const badges = describePatternBadges({
            coefficientOfVariation: 0.0189,
            periodogram: { verdict: 'detected', bestPeriodDays: 0.125, falseAlarmProbability: 0.002 },
            transitCandidate: { verdict: 'possible', periodDays: 2.5, falseAlarmProbability: 0.03 },
        } as never);
        expect(badges.map((badge) => badge.text)).toEqual(['Cycle: 3.0 h', 'Possible repeating dips: 2.50 d']);
        expect(badges[0].tone).toBe('pattern');
        expect(badges[0].title).toContain('0.2%');
        expect(badges[0].title).toContain('1.9%');
    });

    it('words a detected line with its depth range, significance and p-value', async () => {
        const {
            describeFeatureDetail,
            formatEquivalentWidth,
            formatFeatureDepth,
            formatFeaturePValue,
            formatFeatureSignificance,
        } = await import('../utils/starDisplayFormat');
        const detected = line({
            name: 'H-beta',
            verdict: 'detected',
            depth: 0.2,
            depthLower: 0.15,
            depthUpper: 0.26,
            equivalentWidth: 3.24,
            equivalentWidthErr: 0.51,
            significance: 4.26,
            pValue: 0.001,
        });
        expect(formatFeatureDepth(detected)).toBe('20% (15–26%)');
        expect(formatEquivalentWidth(detected)).toBe('3.2 ± 0.5 Å');
        expect(formatFeatureSignificance(detected)).toBe('4.3σ');
        expect(formatFeaturePValue(detected)).toBe('0.1%');
        const detail = describeFeatureDetail(detected);
        expect(detail.label).toBe('Detected');
        expect(detail.explanation).toContain('depth 20% (15–26%)');
        expect(detail.explanation).toContain('4.3σ');
        expect(detail.explanation).not.toContain('expected');
    });

    it('shows a dash for a value the library did not measure', async () => {
        const { formatEquivalentWidth, formatFeatureDepth, formatFeaturePValue, formatFeatureSignificance } = await import(
            '../utils/starDisplayFormat'
        );
        const unmeasured = line({ verdict: 'not_measurable' });
        expect(formatFeatureDepth(unmeasured)).toBe('–');
        expect(formatEquivalentWidth(unmeasured)).toBe('–');
        expect(formatFeatureSignificance(unmeasured)).toBe('–');
        expect(formatFeaturePValue(unmeasured)).toBe('–');
        expect(formatFeatureDepth(line({ depth: 0.1 }))).toBe('10%');
    });

    it('folds away lines with nothing found, and keeps nebula light and not-measurable lines', async () => {
        const { isDepthMeaningful, splitFeaturesForTable, groupFeaturesByKind } = await import('../utils/starDisplayFormat');
        expect(isDepthMeaningful('detected')).toBe(true);
        expect(isDepthMeaningful('possible')).toBe(true);
        expect(isDepthMeaningful('not_measurable')).toBe(false);
        expect(isDepthMeaningful('nebula_light')).toBe(false);
        expect(isDepthMeaningful('not_seen')).toBe(false);
        expect(isDepthMeaningful(undefined)).toBe(false);

        const features = [
            line({ name: 'H-beta', verdict: 'detected' }),
            line({ name: 'H-gamma', verdict: 'not_measurable' }),
            line({ name: 'OIII', verdict: 'nebula_light', lineType: 'emission' }),
            line({ name: 'H-alpha', verdict: 'not_seen' }),
            line({ name: 'G band', verdict: 'not_seen' }),
        ];
        const split = splitFeaturesForTable(features);
        expect(split.shown.map((feature) => feature.name)).toEqual(['H-beta', 'H-gamma', 'OIII']);
        expect(split.hidden.map((feature) => feature.name)).toEqual(['H-alpha', 'G band']);
        expect(split.hiddenSummary).toBe('2 tested, nothing found');
        expect(splitFeaturesForTable(null)).toEqual({ shown: [], hidden: [], hiddenSummary: '' });
        expect(splitFeaturesForTable(features.slice(0, 3)).hiddenSummary).toBe('');

        const groups = groupFeaturesByKind(features);
        expect(groups.absorption.map((feature) => feature.name)).toEqual(['H-beta', 'H-gamma', 'H-alpha', 'G band']);
        expect(groups.emission.map((feature) => feature.name)).toEqual(['OIII']);
    });

    it('keeps labels on one row when they are far apart and stacks close ones', async () => {
        const { assignLabelRows } = await import('../utils/starDisplayFormat');
        // 4600 A across 700 px is about 0.15 px per Angstrom; a 7-character label at 7 px is 49 px wide.
        const far = [
            { x: 4000, text: 'H-delta' },
            { x: 5000, text: 'H-beta' },
            { x: 6000, text: 'Na D' },
        ];
        expect(assignLabelRows(far, 4600, 700, 7, 6)).toEqual([0, 0, 0]);

        // Ca H & K (3965) and H-delta (4117) are 152 A = 23 px apart: the second must move up.
        const close = [
            { x: 3965, text: 'Ca H & K' },
            { x: 4117, text: 'H-delta' },
        ];
        expect(assignLabelRows(close, 4600, 700, 7, 6)).toEqual([0, 1]);
    });

    it('reuses the lower row once a label is clear of the one before it', async () => {
        const { assignLabelRows } = await import('../utils/starDisplayFormat');
        const labels = [
            { x: 4000, text: 'Ca H & K' },
            { x: 4100, text: 'H-delta' },
            { x: 5000, text: 'H-beta' },
        ];
        expect(assignLabelRows(labels, 4600, 700, 7, 6)).toEqual([0, 1, 0]);
    });

    it('returns rows in the order the labels were given, however they are sorted on the axis', async () => {
        const { assignLabelRows } = await import('../utils/starDisplayFormat');
        const labels = [
            { x: 4117, text: 'H-delta' },
            { x: 3965, text: 'Ca H & K' },
        ];
        // The left-most label (index 1) takes row 0.
        expect(assignLabelRows(labels, 4600, 700, 7, 6)).toEqual([1, 0]);
        expect(assignLabelRows([], 4600, 700, 7, 6)).toEqual([]);
        // With no known axis span every label is treated as overlapping, so they are all stacked.
        expect(assignLabelRows(labels, 0, 700, 7, 6)).toEqual([1, 0]);
    });

    it('formats a false-alarm probability', async () => {
        const { formatFalseAlarmProbability } = await import('../utils/starDisplayFormat');
        expect(formatFalseAlarmProbability(0.0005)).toBe('< 0.1%');
        expect(formatFalseAlarmProbability(0.036)).toBe('3.6%');
        expect(formatFalseAlarmProbability(0.47)).toBe('47%');
        expect(formatFalseAlarmProbability(undefined)).toBe('n/a');
    });
});


describe('shortFeatureName', () => {
    it('shortens every feature the backend tests', async () => {
        const { shortFeatureName } = await import('../utils/starDisplayFormat');
        expect(shortFeatureName('Hydrogen Balmer series (H-alpha)')).toBe('H-alpha');
        expect(shortFeatureName('CH and iron blend (G band)')).toBe('G band');
        expect(shortFeatureName('Calcium II H & K')).toBe('Ca H & K');
        expect(shortFeatureName('Magnesium b triplet')).toBe('Mg b');
        expect(shortFeatureName('Sodium D doublet')).toBe('Na D');
        expect(shortFeatureName('Titanium oxide band (4955)')).toBe('TiO 4955');
    });

    it('falls back to the parenthesized text, then the full name', async () => {
        const { shortFeatureName } = await import('../utils/starDisplayFormat');
        expect(shortFeatureName('Some new line (Foo-1)')).toBe('Foo-1');
        expect(shortFeatureName('Plain name')).toBe('Plain name');
    });
});


describe('formatPeriod', () => {
    it('uses minutes, hours or days depending on length', async () => {
        const { formatPeriod } = await import('../utils/starDisplayFormat');
        expect(formatPeriod(0.0031)).toBe('4.5 min');
        expect(formatPeriod(0.25)).toBe('6.0 h');
        expect(formatPeriod(2.345)).toBe('2.35 d');
        expect(formatPeriod(0)).toBe('n/a');
        expect(formatPeriod(undefined)).toBe('n/a');
    });
});

describe('measuredSpectralClass', () => {
    it('reduces a full type to the class letter', () => {
        expect(measuredSpectralClass('A3V')).toBe('A');
        expect(measuredSpectralClass('K0III')).toBe('K');
    });

    it('keeps a stored letter and its emission mark', () => {
        expect(measuredSpectralClass('A')).toBe('A');
        expect(measuredSpectralClass('Be')).toBe('Be');
    });

    it('returns an empty string when there is no class letter', () => {
        expect(measuredSpectralClass('Unknown')).toBe('');
        expect(measuredSpectralClass(null)).toBe('');
        expect(measuredSpectralClass('')).toBe('');
    });
});

/** The spectrum values not yet measured read as a dash (or are left out), never as "NaN". */
describe('spectrum value formatting', () => {
    /** A wavelength is whole ångströms, or a dash. */
    it('formats a wavelength', () => {
        expect(formatWavelength(6562.8)).toBe('6563 Å');
        expect(formatWavelength(null)).toBe('–');
        expect(formatWavelength(Number.NaN)).toBe('–');
    });

    /** A reddening gives its 68% range only when both ends are known. */
    it('formats a reddening with and without its range', () => {
        expect(formatReddening(0.123, 0.08, 0.17)).toBe('0.12 mag (0.08–0.17)');
        expect(formatReddening(0.123, null, 0.17)).toBe('0.12 mag');
        expect(formatReddening(undefined)).toBe('–');
    });

    /** A redshift is null when not measured, so the screen can leave its row out. */
    it('formats a redshift', () => {
        expect(formatRedshift(0.15834, 0.0012)).toBe('0.1583 ± 0.0012');
        expect(formatRedshift(0.15834)).toBe('0.1583');
        expect(formatRedshift(null, 0.001)).toBeNull();
    });

    /** A catalog type of "Unknown" or empty reads as a dash. */
    it('formats a catalog spectral type', () => {
        expect(formatCatalogSpectralType('A0V')).toBe('A0V');
        expect(formatCatalogSpectralType('Unknown')).toBe('–');
        expect(formatCatalogSpectralType('')).toBe('–');
    });

    /** Only the comparison notes with text are listed, color first. */
    it('lists the catalog comparison notes', () => {
        expect(
            catalogComparisonNotes({ colourNote: 'Redder than the catalog.', spectralTypeNote: '', luminosityClassNote: 'A giant.' })
        ).toEqual(['Redder than the catalog.', 'A giant.']);
        expect(catalogComparisonNotes(null)).toEqual([]);
    });
});

describe('formatStarDisplayName', () => {
  it('removes the object-type markers SIMBAD puts before a name', () => {
    expect(formatStarDisplayName('* alf Lyr')).toBe('alf Lyr');
    expect(formatStarDisplayName('** 61 Cyg')).toBe('61 Cyg');
    expect(formatStarDisplayName('V* R Lyr')).toBe('R Lyr');
    expect(formatStarDisplayName('NAME Vega')).toBe('Vega');
  });

  it('keeps other catalog prefixes and a name with no marker', () => {
    expect(formatStarDisplayName('HD 172167')).toBe('HD 172167');
    expect(formatStarDisplayName('Gaia DR3 1')).toBe('Gaia DR3 1');
    expect(formatStarDisplayName('*')).toBe('*');
  });

  it('is applied to list labels', () => {
    expect(formatStarListLabel('* gam Cas')).toBe('gam Cas');
  });
});

describe('plain wording for the Stellar Analysis sentences', () => {
    /** Each class letter gets plain words, and an emission-line class says it has bright lines. */
    it('describes class letters in words', () => {
        expect(describeSpectralClassInWords('G')).toBe('A yellow star like the Sun (class G)');
        expect(describeSpectralClassInWords('M')).toBe('A cool red star (class M)');
        expect(describeSpectralClassInWords('Be')).toBe('A hot blue-white star with bright lines (class Be)');
        expect(describeSpectralClassInWords('C')).toBe('');
    });

    /** Known lines get plain names; an unknown line falls back to its short name. */
    it('gives lines plain names', () => {
        expect(plainFeatureName('Sodium D doublet')).toBe('Sodium');
        expect(plainFeatureName('[O III] 4959+5007')).toBe('Oxygen ([O III])');
        expect(plainFeatureName('Unknown line (X 1234)')).toBe('X 1234');
    });

    /** Periods are written in whole words. */
    it('writes periods in words', () => {
        expect(formatPeriodInWords(3.1)).toBe('3.10 days');
        expect(formatPeriodInWords(0.25)).toBe('6.0 hours');
        expect(formatPeriodInWords(0.03)).toBe('43.2 minutes');
        expect(formatPeriodInWords(null)).toBe('n/a');
    });

    /** A library note becomes a sentence. */
    it('turns a note into a sentence', () => {
        expect(asSentence('the sky shows the same lines')).toBe('The sky shows the same lines.');
        expect(asSentence('Already a sentence.')).toBe('Already a sentence.');
        expect(asSentence('')).toBe('');
    });

    /** The brightness change is read from the library's answer for each setup. */
    it('reads a brightness change from the setups', () => {
        expect(describeBrightnessChange([])).toBe('unknown');
        expect(describeBrightnessChange([{ brightnessChanges: null }])).toBe('not_judged');
        expect(describeBrightnessChange([{}])).toBe('not_judged');
        expect(describeBrightnessChange([{ brightnessChanges: false }, { brightnessChanges: true }])).toBe('changes');
        expect(describeBrightnessChange([{ brightnessChanges: false }, { brightnessChanges: null }])).toBe('steady');
    });
});
