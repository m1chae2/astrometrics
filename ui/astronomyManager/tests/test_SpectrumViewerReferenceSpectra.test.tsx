/**
 * @fileoverview Checks the Spectrum chart: the two dashed reference curves and their legend labels, the plain
 * names on the feature labels, and an x-axis that fits the plotted data.
 */

import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import { render, waitFor, cleanup } from '@testing-library/react';

import { SpectrumViewer, referenceLegendName } from '../components/SpectrumViewer';

/** What the chart asked Plotly to draw. */
interface RecordedPlot {
    data: any[];
    layout: Record<string, any>;
}

let recorded: RecordedPlot[] = [];

/** A star with a spectrum from 4200 to 7600 Å, two reference curves and two named lines. */
function starWithReferences(): any {
    return {
        wavelength: [4200, 5000, 6000, 7600],
        spectrumFlux: [1, 0.8, 0.9, 1.1],
        spectralType: 'F7V',
        spectroscopy: {
            features: [
                { name: 'Hydrogen Balmer series (H-delta)', restWavelength: 4102, lineType: 'absorption', measuredWavelength: 4210, verdict: 'detected' },
                { name: 'Magnesium b triplet', restWavelength: 5175, lineType: 'absorption', measuredWavelength: 5180, verdict: 'possible' },
            ],
            referenceSpectra: [
                { role: 'best_match', type: 'F6V', wavelengthsAngstrom: [4300, 7000], flux: [1, 1] },
                { role: 'catalog', type: 'F8V', wavelengthsAngstrom: [4300, 7000], flux: [0.9, 1] },
            ],
        },
    };
}

/** Waits for the chart to be drawn and returns the last drawing. */
async function lastPlot(): Promise<RecordedPlot> {
    await waitFor(() => expect(recorded.length).toBeGreaterThan(0));
    return recorded[recorded.length - 1];
}

beforeEach(() => {
    recorded = [];
    const record = async (_node: HTMLElement, data: any[], layout?: any) => {
        recorded.push({ data, layout: layout ?? {} });
    };
    (window as any).Plotly = {
        newPlot: record,
        react: record,
        addTraces: async () => undefined,
        deleteTraces: async () => undefined,
        purge: () => undefined,
    };
});

afterEach(() => {
    cleanup();
    delete (window as any).Plotly;
});

describe('SpectrumViewer reference spectra', () => {
    /** A grid wider than the measurement (brightness null or NaN outside it) does not widen the axis. */
    it('fits the x-axis to the samples with a finite brightness only', async () => {
        const wavelength: number[] = [];
        const spectrumFlux: (number | null)[] = [];
        for (let angstrom = 3800; angstrom <= 10000; angstrom += 1) {
            wavelength.push(angstrom);
            const measured = angstrom >= 4207 && angstrom <= 7991;
            spectrumFlux.push(measured ? 1 : angstrom % 2 === 0 ? null : Number.NaN);
        }
        render(<SpectrumViewer astronomyData={{ wavelength, spectrumFlux, spectroscopy: { features: [] } } as any} loading={false} />);
        const plot = await lastPlot();
        const [low, high] = plot.layout.xaxis.range;
        const margin = (7991 - 4207) * 0.02;
        expect(low).toBeCloseTo(4207 - margin, 3);
        expect(high).toBeCloseTo(7991 + margin, 3);
    });

    /** Both curves are thin dashed lines with the agreed legend labels and no hover readout. */
    it('draws the best match and the catalog curve as dashed lines with their labels', async () => {
        render(<SpectrumViewer astronomyData={starWithReferences()} loading={false} />);
        const plot = await lastPlot();

        const dashed = plot.data.filter((trace) => trace.line?.dash === 'dash');
        expect(dashed.map((trace) => trace.name)).toEqual(['Best match F6V', 'Near catalog type F7V']);
        for (const trace of dashed) {
            expect(trace.line.width).toBe(1);
            expect(trace.hoverinfo).toBe('none');
            expect(trace.showlegend).toBe(true);
        }
        expect(dashed[0].line.color).not.toBe(dashed[1].line.color);
        expect(plot.layout.showlegend).toBe(true);
        // Clicks need a hover mode, but no trace may draw a hover label.
        expect(plot.layout.hovermode).toBe('closest');
        expect(plot.data.every((trace: any) => trace.hoverinfo === 'none')).toBe(true);
    });

    /** Detected is solid; possible is dashed when the best fit shows it and dotted when not or unknown. */
    it('draws detected lines solid, expected possible lines dashed and other possible lines dotted', async () => {
        const star = starWithReferences();
        star.spectroscopy.features = [
            { name: 'Hydrogen Balmer series (H-delta)', restWavelength: 4102, lineType: 'absorption', measuredWavelength: 4210, verdict: 'detected', expectedByBestFit: false },
            { name: 'Magnesium b triplet', restWavelength: 5175, lineType: 'absorption', measuredWavelength: 5180, verdict: 'possible', expectedByBestFit: true },
            { name: 'Sodium D doublet', restWavelength: 5893, lineType: 'absorption', measuredWavelength: 5890, verdict: 'possible', expectedByBestFit: false },
            { name: 'Hydrogen Balmer series (H-alpha)', restWavelength: 6563, lineType: 'absorption', measuredWavelength: 6560, verdict: 'possible', expectedByBestFit: null },
        ];
        render(<SpectrumViewer astronomyData={star} loading={false} />);
        const plot = await lastPlot();
        const dashes = plot.layout.shapes.map((shape: any) => shape.line.dash);
        expect(dashes).toEqual(['solid', 'dash', 'dot', 'dot']);
    });

    /** A reference of another type is never named as the catalog type. */
    it('names one type only: the catalog type, and "near" when the reference differs', () => {
        const curve = { role: 'catalog', type: 'F8V' } as any;
        expect(referenceLegendName(curve, 'F8V')).toBe('Catalog type F8V');
        expect(referenceLegendName(curve, '')).toBe('Catalog type F8V');
        expect(referenceLegendName({ ...curve, type: 'K2V' }, 'K2II')).toBe('Near catalog type K2II');
    });

    /** A star with no reference curves has no legend. */
    it('shows no legend without reference curves', async () => {
        const star = starWithReferences();
        star.spectroscopy.referenceSpectra = [];
        render(<SpectrumViewer astronomyData={star} loading={false} />);
        const plot = await lastPlot();

        expect(plot.data).toHaveLength(1);
        expect(plot.layout.showlegend).toBe(false);
    });
});

describe('SpectrumViewer labels and axis', () => {
    /** The feature labels use the same plain names as the Stellar Analysis panel. */
    it('labels the lines with their plain names', async () => {
        render(<SpectrumViewer astronomyData={starWithReferences()} loading={false} />);
        const plot = await lastPlot();

        const texts = plot.layout.annotations.map((annotation: any) => String(annotation.text).replace(/<\/?b>/g, ''));
        expect(texts).toEqual(['Hydrogen (Hδ)', 'Magnesium']);
    });

    /** A blend partner that is not drawn is still named on the label. */
    it('names a blend partner that is not drawn', async () => {
        const star = starWithReferences();
        star.spectroscopy.features = [
            { name: 'He I 5876', restWavelength: 5876, lineType: 'absorption', measuredWavelength: 5877, verdict: 'possible', blendedWith: 'Sodium D doublet' },
        ];
        render(<SpectrumViewer astronomyData={star} loading={false} />);
        const plot = await lastPlot();

        const texts = plot.layout.annotations.map((annotation: any) => String(annotation.text).replace(/<\/?b>/g, ''));
        expect(texts).toEqual(['Helium / Sodium']);
    });

    /** The x-axis fits the spectrum and the references with a small margin, not a fixed 3000 to 10000. */
    it('sets the x-axis to the plotted data with a small margin', async () => {
        render(<SpectrumViewer astronomyData={starWithReferences()} loading={false} />);
        const plot = await lastPlot();

        const [low, high] = plot.layout.xaxis.range;
        expect(plot.layout.xaxis.autorange).toBe(false);
        expect(low).toBeLessThan(4200);
        expect(low).toBeGreaterThan(4100);
        expect(high).toBeGreaterThan(7600);
        expect(high).toBeLessThan(7800);
    });
});

describe('SpectrumViewer feature markers', () => {
    /** A line outside the observed samples is not drawn, and does not stretch the x-axis. */
    it('leaves out a line that lies outside the observed samples', async () => {
        const star = starWithReferences();
        star.spectroscopy.referenceSpectra = [];
        star.spectroscopy.features.push({
            name: 'Calcium II H & K', restWavelength: 3950, lineType: 'absorption', measuredWavelength: 3950, verdict: 'detected',
        });
        render(<SpectrumViewer astronomyData={star} loading={false} />);
        const plot = await lastPlot();

        expect(plot.layout.shapes).toHaveLength(2);
        expect(plot.layout.annotations).toHaveLength(2);
        expect(plot.layout.xaxis.range[0]).toBeGreaterThan(4100);
    });
});
