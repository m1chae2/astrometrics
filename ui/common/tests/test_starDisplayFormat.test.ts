/**
 * @fileoverview Tests for the shared star text-formatting helpers in
 * ui/common/utils/starDisplayFormat.ts.
 */

import { describe, expect, it } from 'vitest';
import {
    featureLineDash,
    featureLabelWithPartners,
    plainFeatureName,
    buildStarListSubtitle,
    formatCatalogMagnitude,
    formatDeclinationSexagesimal,
    formatRightAscensionSexagesimal,
    formatClassSubtitle,
    formatStarListLabel,
    formatStarDisplayName,
    formatTimeSpan,
    selectLightCurveSeries,
    spectralClassLetter,
    measuredSpectralClass,
    formatCatalogSpectralType,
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
        expect(formatCatalogMagnitude({ magnitude: 7.479027271270752, has_catalog_magnitude: true })).toBe('7.48');
        expect(formatCatalogMagnitude({ magnitude: 0.03, has_catalog_magnitude: true })).toBe('0.03'); // Vega
    });

    it('shows nothing when the library says it is not a catalog magnitude', () => {
        expect(formatCatalogMagnitude({ magnitude: -16.38, has_catalog_magnitude: false })).toBeNull();
        expect(formatCatalogMagnitude({ magnitude: 0, has_catalog_magnitude: false })).toBeNull();
        expect(formatCatalogMagnitude({ magnitude: 7.48 })).toBeNull();
        expect(formatCatalogMagnitude({})).toBeNull();
    });
});

describe('buildStarListSubtitle', () => {
    it('joins the magnitude and spectral type', () => {
        expect(buildStarListSubtitle({ magnitude: 7.48, has_catalog_magnitude: true, spectral_type: 'M2V' })).toBe(
            'mag 7.48 · M2V'
        );
    });

    it('says when a star has no catalog match', () => {
        expect(
            buildStarListSubtitle({ id: 'FIELD_J10.0007+39.5771', magnitude: -16.4, has_catalog_magnitude: false })
        ).toBe('no catalog match');
    });

    it('leaves out what is unknown', () => {
        expect(buildStarListSubtitle({ magnitude: -16.4, has_catalog_magnitude: false, spectral_type: 'Unknown' })).toBe('');
        expect(buildStarListSubtitle({ magnitude: 9, has_catalog_magnitude: true, spectral_type: '' })).toBe('mag 9.00');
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

describe('formatClassSubtitle', () => {
    it('gives the class and the percent when there is a probability', () => {
        expect(formatClassSubtitle('B', 0.924, false)).toBe('B · 92% likely');
    });

    it('says emission-line star when the class has no probability by design', () => {
        expect(formatClassSubtitle('B', null, true)).toBe('B · emission-line star');
    });

    it('gives just the class when there is no probability and no emission', () => {
        expect(formatClassSubtitle('K', undefined, false)).toBe('K');
    });

    it('says not yet classified when there is no class', () => {
        expect(formatClassSubtitle('', null, false)).toBe('not yet classified');
        expect(formatClassSubtitle(undefined, 0.9, true)).toBe('not yet classified');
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
            fluxes_normalized: [17, 18],
            fluxes_detrended: [17.5, 17.6],
        });
        expect(series.values).toEqual([17.5, 17.6]);
        expect(series.axisTitle).toContain('Relative flux');
    });

    it('falls back to raw flux in ADU when a series does not match the timestamps', () => {
        const series = selectLightCurveSeries({
            timestamps,
            fluxes: [28000, 29000],
            fluxes_detrended: [17.5],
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
        rest_wavelength: 4861,
        line_type: 'absorption',
        measured_wavelength: null,
        depth: null,
        depth_lower: null,
        depth_upper: null,
        equivalent_width: null,
        equivalent_width_err: null,
        significance: null,
        p_value: null,
        verdict: 'not_seen',
        blended_with: null,
        ...fields,
    } as never;
}

describe('spectral type and verdict helpers', () => {
    it('describes the measured type with its 68% range and class probability', async () => {
        const { describeClassification } = await import('../utils/starDisplayFormat');
        const description = describeClassification({
            self_determined_spectral_type: 'A5',
            spectral_type_range: ['A2', 'F0'],
            class_probability: 0.93,
        } as never);
        expect(description?.badgeText).toBe('Spectrum: A (93% likely)');
        expect(description?.spectralClass).toBe('A');
        expect(description?.rangeText).toBe('A to F');
        expect(description?.probabilityText).toBe('93%');
        expect(description?.hoverText).toContain('68% range');
    });

    it('shows one class for a range inside one class, and no range when none is given', async () => {
        const { describeClassification, formatSpectralTypeRange } = await import('../utils/starDisplayFormat');
        expect(formatSpectralTypeRange(['K1', 'K5'])).toBe('K');
        expect(formatSpectralTypeRange(null)).toBeNull();
        expect(formatSpectralTypeRange(['K1'])).toBeNull();
        const description = describeClassification({ self_determined_spectral_type: 'K2' } as never);
        expect(description?.badgeText).toBe('Spectrum: K');
        expect(description?.rangeText).toBeNull();
        expect(description?.probabilityText).toBeNull();
    });

    it('words the type the same whether or not the library found it far from the catalog type', async () => {
        const { describeClassification } = await import('../utils/starDisplayFormat');
        const description = describeClassification({
            self_determined_spectral_type: 'G0',
            catalog_comparison: { spectral_type_note: 'Five subtypes from the catalog type.' },
        } as never);
        expect(description?.badgeText).toBe('Spectrum: G');
        expect(description?.hoverText).not.toContain('catalog');
    });

    it('describes nothing when no type was determined', async () => {
        const { describeClassification } = await import('../utils/starDisplayFormat');
        expect(describeClassification({ self_determined_spectral_type: 'Unknown' } as never)).toBeNull();
        expect(describeClassification({ self_determined_spectral_type: '' } as never)).toBeNull();
        expect(describeClassification(null)).toBeNull();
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

    /** Not-measurable lines are dropped for display, and their names are listed so labels can leave them out. */
    it('hides not-measurable lines and lists their names', async () => {
        const { displayableFeatures, notMeasurableFeatureNames } = await import('../utils/starDisplayFormat');
        const features = [
            line({ name: 'H-beta', verdict: 'not_measurable', measured_wavelength: 4880 }),
            line({ name: 'Mg b', verdict: 'not_measurable' }),
            line({ name: 'H-alpha', verdict: 'detected', measured_wavelength: 6563 }),
            line({ name: 'Na D', verdict: 'not_seen' }),
        ];
        expect(displayableFeatures(features).map((feature) => feature.name)).toEqual(['H-alpha', 'Na D']);
        expect(displayableFeatures(null)).toEqual([]);
        expect([...notMeasurableFeatureNames(features)]).toEqual(['H-beta', 'Mg b']);
    });

    it('draws a line where it was found, else where it sits at rest', async () => {
        const { featureWavelength } = await import('../utils/starDisplayFormat');
        expect(featureWavelength(line({ rest_wavelength: 6563, measured_wavelength: 6565 }))).toBe(6565);
        expect(featureWavelength(line({ rest_wavelength: 6563 }))).toBe(6563);
    });

    it('shows one chip when no type is known, and two only when each says something', async () => {
        const { describeStarTypeBadges } = await import('../utils/starDisplayFormat');
        const spectrum = { self_determined_spectral_type: 'B1', class_probability: 0.87 } as never;
        const disagreeingSpectrum = {
            self_determined_spectral_type: 'B1',
            class_probability: 0.87,
            catalog_comparison: { spectral_type_note: 'Far from the catalog type.' },
        } as never;

        // Neither the catalog nor the spectrum names a type: one grey chip.
        const unknown = describeStarTypeBadges('Unknown', { self_determined_spectral_type: '' } as never);
        expect(unknown.map((badge) => badge.text)).toEqual(['Type: unknown']);
        expect(unknown[0].tone).toBe('neutral');
        expect(describeStarTypeBadges('', null).map((badge) => badge.text)).toEqual(['Type: unknown']);

        // Only the spectrum names a type.
        expect(describeStarTypeBadges('Unknown', spectrum).map((badge) => badge.text)).toEqual([
            'Spectrum: B (87% likely)',
        ]);

        // Only the catalog has a type and there is no spectrum: one chip.
        expect(describeStarTypeBadges('K2', null).map((badge) => badge.text)).toEqual(['Catalog: K2']);

        // Both name a type, and the library says they disagree: the chip is worded the same way.
        const disagreeing = describeStarTypeBadges('K2', disagreeingSpectrum);
        expect(disagreeing.map((badge) => badge.text)).toEqual(['Catalog: K2', 'Spectrum: B (87% likely)']);
        expect(disagreeing[1].tone).toBe('measured');

        // Both agree.
        const agreeing = describeStarTypeBadges('B2', spectrum);
        expect(agreeing[1].tone).toBe('measured');
    });

    it('shows a pattern chip only for a detected or possible pattern', async () => {
        const { describePatternBadges } = await import('../utils/starDisplayFormat');
        expect(describePatternBadges(null)).toEqual([]);
        expect(
            describePatternBadges({
                coefficient_of_variation: 0.19,
                periodogram: { verdict: 'not_detected', best_period_days: 0.1, false_alarm_probability: 0.5 },
                transit_candidate: { verdict: 'insufficient_data' },
            } as never)
        ).toEqual([]);

        const badges = describePatternBadges({
            coefficient_of_variation: 0.0189,
            periodogram: { verdict: 'detected', best_period_days: 0.125, false_alarm_probability: 0.002 },
            transit_candidate: { verdict: 'possible', period_days: 2.5, false_alarm_probability: 0.03 },
        } as never);
        expect(badges.map((badge) => badge.text)).toEqual(['Cycle: 3.0 h', 'Possible repeating dips: 2.50 d']);
        expect(badges[0].tone).toBe('pattern');
        expect(badges[0].title).toContain('0.2%');
        expect(badges[0].title).toContain('1.9%');
    });

    it('words a line depth as a percentage, and shows a dash when it was not measured', async () => {
        const { formatFeatureDepth } = await import('../utils/starDisplayFormat');
        const detected = line({ name: 'H-beta', verdict: 'detected', depth: 0.2, depth_lower: 0.15, depth_upper: 0.26 });
        expect(formatFeatureDepth(detected)).toBe('20%');
        expect(formatFeatureDepth(line({ verdict: 'not_measurable' }))).toBe('–');
        expect(formatFeatureDepth(line({ depth: 0.1 }))).toBe('10%');
    });

    it('groups lines by kind', async () => {
        const { groupFeaturesByKind } = await import('../utils/starDisplayFormat');

        const features = [
            line({ name: 'H-beta', verdict: 'detected' }),
            line({ name: 'H-gamma', verdict: 'not_measurable' }),
            line({ name: 'OIII', verdict: 'nebula_light', line_type: 'emission' }),
            line({ name: 'H-alpha', verdict: 'not_seen' }),
            line({ name: 'G band', verdict: 'not_seen' }),
        ];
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
});


describe('shortFeatureName', () => {
    it('shortens every feature the backend tests', async () => {
        const { shortFeatureName } = await import('../utils/starDisplayFormat');
        expect(shortFeatureName('Hydrogen Balmer series (H-alpha)')).toBe('H-alpha');
        expect(shortFeatureName('G band (CH)')).toBe('G band');
        expect(shortFeatureName('CH and iron blend (G band)')).toBe('G band');
        expect(shortFeatureName('Calcium II H & K')).toBe('Ca H & K');
        expect(shortFeatureName('Magnesium b triplet')).toBe('Mg b');
        expect(shortFeatureName('Sodium D doublet')).toBe('Na D');
        expect(shortFeatureName('Titanium oxide band (6231)')).toBe('TiO 6231');
    });

    /** Results stored before the band had one row still show their five names. */
    it('names the titanium oxide bands of new and old results', async () => {
        const { shortFeatureName, plainFeatureName } = await import('../utils/starDisplayFormat');
        expect(plainFeatureName('Titanium oxide band (6231)')).toBe('Titanium oxide (6231 Å)');
        for (const head of [4955, 5167, 5448, 6159, 7054]) {
            expect(shortFeatureName(`Titanium oxide band (${head})`)).toBe(`TiO ${head}`);
            expect(plainFeatureName(`Titanium oxide band (${head})`)).toBe(`Titanium oxide (${head} Å)`);
        }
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
    /** A catalog type of "Unknown" or empty reads as a dash. */
    it('formats a catalog spectral type', () => {
        expect(formatCatalogSpectralType('A0V')).toBe('A0V');
        expect(formatCatalogSpectralType('Unknown')).toBe('–');
        expect(formatCatalogSpectralType('')).toBe('–');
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

describe('plain wording for the Stellar Analysis rows', () => {
    /** Known lines get plain names; an unknown line falls back to its short name. */
    it('gives lines plain names', () => {
        expect(plainFeatureName('Sodium D doublet')).toBe('Sodium');
        expect(plainFeatureName('[O III] 4959+5007')).toBe('Oxygen ([O III])');
        expect(plainFeatureName('Unknown line (X 1234)')).toBe('X 1234');
    });

    /** The label names every blend partner once, drawn or not, and never repeats the line's own name. */
    it('names every blend partner on a label', () => {
        expect(featureLabelWithPartners('He I 5876', 'Sodium D doublet')).toBe('Helium / Sodium');
        expect(featureLabelWithPartners('Sodium D doublet', 'Sodium D doublet, He I 5876')).toBe('Sodium / Helium');
        expect(featureLabelWithPartners('Sodium D doublet', null)).toBe('Sodium');
        expect(featureLabelWithPartners('Sodium D doublet', '')).toBe('Sodium');
    });

    /** A blend partner that is not measurable is not named on the label. */
    it('leaves a not-measurable blend partner off the label', () => {
        expect(featureLabelWithPartners('He I 5876', 'Sodium D doublet', new Set(['Sodium D doublet']))).toBe('Helium');
        expect(featureLabelWithPartners('He I 5876', 'Sodium D doublet', new Set(['H-beta']))).toBe('Helium / Sodium');
    });

    it('formats a false-alarm probability', async () => {
        const { formatFalseAlarmProbability } = await import('../utils/starDisplayFormat');
        expect(formatFalseAlarmProbability(0.0005)).toBe('< 0.1%');
        expect(formatFalseAlarmProbability(0.036)).toBe('3.6%');
        expect(formatFalseAlarmProbability(0.47)).toBe('47%');
        expect(formatFalseAlarmProbability(undefined)).toBe('n/a');
    });
});

describe('featureLineDash', () => {
    /** The three chart styles follow the verdict and the best-fit expectation. */
    it('gives solid, dash and dot by verdict and expectation', () => {
        expect(featureLineDash({ verdict: 'detected', expected_by_best_fit: false })).toBe('solid');
        expect(featureLineDash({ verdict: 'possible', expected_by_best_fit: true })).toBe('dash');
        expect(featureLineDash({ verdict: 'possible', expected_by_best_fit: false })).toBe('dot');
        expect(featureLineDash({ verdict: 'possible', expected_by_best_fit: null })).toBe('dot');
        expect(featureLineDash({ verdict: 'possible' })).toBe('dot');
        expect(featureLineDash({ verdict: 'not_measurable', expected_by_best_fit: true })).toBe('dot');
    });
});
