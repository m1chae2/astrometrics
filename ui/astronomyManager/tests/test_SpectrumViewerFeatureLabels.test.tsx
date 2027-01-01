/**
 * @fileoverview Checks where the Spectrum chart puts its feature labels: centered on the line, anchored at the
 * line when centering would cut the label at an edge, on a higher row when two would overlap, and placed again
 * for the real chart width and after the user zooms.
 */

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, waitFor, cleanup, fireEvent, act } from '@testing-library/react';

import { SpectrumViewer, placeFeatureLabels } from '../components/SpectrumViewer';

/** The wavelength range of BD+34 181's spectrum, in Angstroms. */
const RANGE: [number, number] = [4210, 8000];
/** The chart's space beside the plot area, in pixels. */
const MARGINS = { left: 60, right: 20 };
/** A 36-character label, about 252 pixels wide. */
const LONG_TEXT = 'Hydrogen (Hγ) / G band (CH molecule)';

/** The annotations of every drawing the chart asked Plotly for. */
let drawnAnnotations: any[][] = [];
/** The listener the chart gave Plotly for zoom changes. */
let zoomListener: (() => void) | null = null;

/** A star with BD+34 181's two drawn lines. */
function star(): any {
    return {
        id: 'BD+34 181',
        wavelength: [4210, 4329, 4850, 8000],
        spectrumFlux: [1, 0.8, 0.9, 1.0],
        spectroscopy: {
            features: [
                { name: 'Hydrogen Balmer series (H-gamma)', blended_with: 'G band (CH)', line_type: 'absorption', measured_wavelength: 4329, verdict: 'detected' },
                { name: 'Hydrogen Balmer series (H-beta)', line_type: 'absorption', measured_wavelength: 4850, verdict: 'detected' },
            ],
            reference_spectra: [],
        },
    };
}

/** The anchor of each feature label in the last drawing, in the order of the lines. */
function lastAnchors(): string[] {
    return drawnAnnotations[drawnAnnotations.length - 1].map((annotation) => annotation.xanchor);
}

beforeEach(() => {
    drawnAnnotations = [];
    zoomListener = null;
    const record = async (node: any, _data: any[], layout?: any) => {
        node.on = (name: string, listener: () => void) => {
            if (name === 'plotly_relayout') zoomListener = listener;
        };
        drawnAnnotations.push(layout?.annotations ?? []);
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
    vi.restoreAllMocks();
    delete (window as any).Plotly;
});

describe('placeFeatureLabels', () => {
    it('starts a long label at its line near the left edge and ends it there near the right edge', () => {
        for (const plotWidth of [620, 1320]) {
            const placements = placeFeatureLabels(
                [{ x: 4230, text: LONG_TEXT }, { x: 7980, text: LONG_TEXT }],
                RANGE,
                plotWidth,
                MARGINS
            );
            expect(placements.map((placement) => placement.xanchor)).toEqual(['left', 'right']);
        }
    });

    it('keeps a label centered in the middle, and near an edge when the margin holds it', () => {
        const placements = placeFeatureLabels(
            [{ x: 6000, text: LONG_TEXT }, { x: 4230, text: 'Sodium' }],
            RANGE,
            620,
            MARGINS
        );
        expect(placements).toEqual([{ xanchor: 'center', row: 0 }, { xanchor: 'center', row: 0 }]);
    });

    it('puts an edge label above its neighbor, so the neighbor leader does not cross it', () => {
        const placements = placeFeatureLabels(
            [{ x: 4329, text: LONG_TEXT }, { x: 4850, text: 'Hydrogen (Hβ)' }],
            RANGE,
            620,
            MARGINS
        );
        expect(placements).toEqual([{ xanchor: 'left', row: 1 }, { xanchor: 'center', row: 0 }]);

        const mirrored = placeFeatureLabels(
            [{ x: 7360, text: 'Hydrogen (Hα)' }, { x: 7900, text: LONG_TEXT }],
            RANGE,
            620,
            MARGINS
        );
        expect(mirrored).toEqual([{ xanchor: 'center', row: 0 }, { xanchor: 'right', row: 1 }]);
    });

    it('stacks two labels that both start at their lines, the left one higher', () => {
        const placements = placeFeatureLabels(
            [{ x: 4230, text: LONG_TEXT }, { x: 4330, text: LONG_TEXT }],
            RANGE,
            620,
            MARGINS
        );
        expect(placements).toEqual([{ xanchor: 'left', row: 1 }, { xanchor: 'left', row: 0 }]);
    });

    it('gives a line outside the view no row', () => {
        const placements = placeFeatureLabels(
            [{ x: 4329, text: LONG_TEXT }, { x: 4850, text: 'Hydrogen (Hβ)' }],
            [4800, 4900],
            620,
            MARGINS
        );
        expect(placements[1]).toEqual({ xanchor: 'center', row: 0 });
    });

    it('stacks every label when the range is unknown', () => {
        const placements = placeFeatureLabels(
            [{ x: 4329, text: 'Sodium' }, { x: 4850, text: 'Helium' }],
            null,
            620,
            MARGINS
        );
        expect(placements).toEqual([{ xanchor: 'center', row: 0 }, { xanchor: 'center', row: 1 }]);
    });
});

describe('SpectrumViewer feature labels', () => {
    it('anchors the label of BD+34 181 that would be cut, on its own row', async () => {
        render(<SpectrumViewer astronomyData={star()} loading={false} />);
        await waitFor(() => expect(drawnAnnotations.length).toBeGreaterThan(0));
        const [gamma, beta] = drawnAnnotations[drawnAnnotations.length - 1];
        expect(gamma.text).toContain(LONG_TEXT);
        expect(gamma.xanchor).toBe('left');
        expect(beta.xanchor).toBe('center');
        expect(gamma.ay).toBeLessThan(beta.ay);
    });

    it('places the labels from the real chart width', async () => {
        // Wide enough that the line sits far enough from the edge for a centered label.
        vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(3080);
        render(<SpectrumViewer astronomyData={star()} loading={false} />);
        await waitFor(() => expect(drawnAnnotations.length).toBeGreaterThan(0));
        await waitFor(() => expect(lastAnchors()).toEqual(['center', 'center']));
    });

    it('places the labels again for the range the user zoomed to', async () => {
        const { container } = render(<SpectrumViewer astronomyData={star()} loading={false} />);
        await waitFor(() => expect(drawnAnnotations.length).toBeGreaterThan(0));
        const plot = container.querySelector('.astronomy-plot') as any;

        fireEvent.pointerDown(plot);
        plot._fullLayout = { xaxis: { range: [4400, 4860] } };
        act(() => zoomListener?.());

        // Hydrogen beta is now at the right edge of the view.
        await waitFor(() => expect(lastAnchors()[1]).toBe('right'));
    });
});
