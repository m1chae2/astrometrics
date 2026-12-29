/**
 * @fileoverview Checks the Spectrum chart's zoom memory, normalized flux and click markers: the zoom key changes with the
 * star, a click snaps to the nearest measured sample and draws a line and label, a line within one
 * resolution element is named, clicks add markers or remove one near the click, and a click off the line keeps them.
 */

import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import { render, waitFor, cleanup, fireEvent, act } from '@testing-library/react';

import {
    SpectrumViewer,
    nearestSampleWavelength,
    markerLabelText,
    viewRevisionKey,
    normalizationFactor,
    scaleFlux,
    markerRemovalDistance,
    toggleMarker,
    assignMarkerRows,
} from '../components/SpectrumViewer';

/** What the chart asked Plotly to draw. */
interface RecordedPlot {
    data: any[];
    layout: Record<string, any>;
}

let recorded: RecordedPlot[] = [];

/** A star with a spectrum, one named line near 6563 Å, and a stated resolution of 40 Å. */
function star(id: string): any {
    return {
        id,
        wavelength: [4200, 5000, 6500, 6600, 7600],
        spectrumFlux: [1, 0.8, 0.9, 1.0, 1.1],
        spectral_type: 'A0V',
        spectroscopy: {
            resolution_element_angstrom: 40,
            features: [
                { name: 'Hydrogen Balmer series (H-alpha)', rest_wavelength: 6563, line_type: 'absorption', measured_wavelength: 6563, verdict: 'detected' },
            ],
            reference_spectra: [],
        },
    };
}

/** Waits for a drawing and returns the last one. */
async function lastPlot(): Promise<RecordedPlot> {
    await waitFor(() => expect(recorded.length).toBeGreaterThan(0));
    return recorded[recorded.length - 1];
}

/** Sends Plotly's click event for a point on the given curve. */
function clickPoint(container: HTMLElement, curveNumber: number, x: number): void {
    const node = container.querySelector('.astronomy-plot') as HTMLElement;
    const event: any = new Event('plotly_click');
    event.points = [{ curveNumber, x, y: 1 }];
    act(() => {
        node.dispatchEvent(event);
        // The browser then sends the ordinary click, which bubbles to the chart's frame.
        fireEvent.click(node);
    });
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

describe('SpectrumViewer zoom memory', () => {
    it('keeps one zoom key for a star and changes it for another star', async () => {
        const { rerender } = render(<SpectrumViewer astronomyData={star('A')} loading={false} />);
        const first = (await lastPlot()).layout.uirevision;
        rerender(<SpectrumViewer astronomyData={star('A')} loading={false} />);
        expect((await lastPlot()).layout.uirevision).toBe(first);
        rerender(<SpectrumViewer astronomyData={star('B')} loading={false} />);
        await waitFor(() => expect(recorded[recorded.length - 1].layout.uirevision).not.toBe(first));
    });

    it('builds the key from the star and the full range', () => {
        expect(viewRevisionKey('A', [1, 2])).toBe('A|1|2');
        expect(viewRevisionKey('A', null)).toBe('A');
    });
});

/** The test star resampled every 100 Angstroms, so a click sits near its neighbours as on a real spectrum. */
function evenStar(id: string): any {
    const data = star(id);
    data.wavelength = Array.from({ length: 35 }, (_, index) => 4200 + index * 100);
    data.spectrumFlux = data.wavelength.map(() => 1);
    return data;
}

describe('SpectrumViewer click marker', () => {
    it('snaps to the nearest sample, draws a line and names the line within one resolution element', async () => {
        const { container } = render(<SpectrumViewer astronomyData={star('A')} loading={false} />);
        await lastPlot();
        clickPoint(container, 0, 6590);
        await waitFor(() => {
            const layout = recorded[recorded.length - 1].layout;
            const marker = layout.shapes.find((shape: any) => shape.x0 === 6600);
            expect(marker).toBeDefined();
            expect(marker.line.dash).toBeUndefined();
            expect(layout.annotations.some((note: any) => String(note.text).startsWith('6,600 Å · '))).toBe(true);
        });
    });

    /** The x positions of the white marker lines in the last drawing. */
    function markerPositions(): number[] {
        const layout = recorded[recorded.length - 1].layout;
        return layout.shapes
            .filter((shape: any) => shape.line.color === '#ffffff' || shape.line.width === 1.5)
            .map((shape: any) => shape.x0);
    }

    it('keeps several markers and puts close labels at different heights', async () => {
        const dense = star('A');
        dense.wavelength = [6400, 6500, 6510, 6520, 6530, 6540, 6550, 6560, 6570, 6580, 6590, 6700];
        dense.spectrumFlux = dense.wavelength.map(() => 1);
        const { container } = render(<SpectrumViewer astronomyData={dense} loading={false} />);
        await lastPlot();
        clickPoint(container, 0, 6540);
        clickPoint(container, 0, 6580);
        await waitFor(() => expect(markerPositions()).toEqual([6540, 6580]));
        const layout = recorded[recorded.length - 1].layout;
        const shifts = layout.annotations.filter((note: any) => note.yshift !== undefined).map((note: any) => note.yshift);
        expect(new Set(shifts).size).toBeGreaterThan(1);
    });

    it('removes a marker when a click lands near it, and adds one when it does not', async () => {
        const { container } = render(<SpectrumViewer astronomyData={evenStar('A')} loading={false} />);
        await lastPlot();
        clickPoint(container, 0, 5000);
        clickPoint(container, 0, 6500);
        await waitFor(() => expect(markerPositions()).toEqual([5000, 6500]));
        clickPoint(container, 0, 5000);
        await waitFor(() => expect(markerPositions()).toEqual([6500]));
    });

    it('leaves the markers alone on a click away from the line or on a reference curve', async () => {
        const { container } = render(<SpectrumViewer astronomyData={star('A')} loading={false} />);
        await lastPlot();
        clickPoint(container, 0, 5000);
        await waitFor(() => expect(markerPositions()).toEqual([5000]));
        fireEvent.click(container.firstElementChild as HTMLElement);
        clickPoint(container, 1, 5000);
        await waitFor(() => expect(markerPositions()).toEqual([5000]));
    });

    it('clears every marker when another star opens', async () => {
        const { container, rerender } = render(<SpectrumViewer astronomyData={evenStar('A')} loading={false} />);
        await lastPlot();
        clickPoint(container, 0, 5000);
        clickPoint(container, 0, 6500);
        await waitFor(() => expect(markerPositions()).toEqual([5000, 6500]));
        rerender(<SpectrumViewer astronomyData={star('B')} loading={false} />);
        await waitFor(() => expect(markerPositions()).toEqual([]));
    });
});

describe('removing a marker with one click', () => {
    /** A star sampled finely at the blue end and coarsely elsewhere, so the smallest gap is not the local gap. */
    function unevenStar(): any {
        const data = star('U');
        data.wavelength = [5000, 5001, 5002, 6000, 6100, 6200, 6300, 7000];
        data.spectrumFlux = data.wavelength.map(() => 1);
        return data;
    }

    /** The x positions of the white marker lines in the last drawing. */
    function positions(): number[] {
        return recorded[recorded.length - 1].layout.shapes
            .filter((shape: any) => shape.line.width === 1.5)
            .map((shape: any) => shape.x0);
    }

    it('removes marker 2 with one click after marker 1 was removed, even a sample off or on another curve', async () => {
        const { container } = render(<SpectrumViewer astronomyData={unevenStar()} loading={false} />);
        await lastPlot();
        clickPoint(container, 0, 5001);
        clickPoint(container, 0, 6100);
        await waitFor(() => expect(positions()).toEqual([5001, 6100]));
        clickPoint(container, 0, 5001);
        await waitFor(() => expect(positions()).toEqual([6100]));
        // One sample off the marker, where the gap is 100 and the smallest gap anywhere is 1.
        clickPoint(container, 0, 6200);
        await waitFor(() => expect(positions()).toEqual([]));
    });

    it('removes a marker when the click reports a reference curve near it, and adds nothing', async () => {
        const { container } = render(<SpectrumViewer astronomyData={unevenStar()} loading={false} />);
        await lastPlot();
        clickPoint(container, 0, 6100);
        await waitFor(() => expect(positions()).toEqual([6100]));
        clickPoint(container, 1, 6150);
        await waitFor(() => expect(positions()).toEqual([]));
        clickPoint(container, 1, 6150);
        await waitFor(() => expect(positions()).toEqual([]));
    });
});

describe('normalized flux', () => {
    /** A star with samples in the 5,450 to 5,650 window whose median is 4, and a reference with none there. */
    function starWithWindow(): any {
        const data = star('N');
        data.wavelength = [5000, 5500, 5556, 5600, 7000];
        data.spectrumFlux = [2, 3, 4, 8, 20];
        data.spectroscopy.reference_spectra = [
            { role: 'best_match', type: 'F6V', wavelengths_angstrom: [5500, 5600], flux: [10, 30] },
            { role: 'catalog', type: 'F8V', wavelengths_angstrom: [4000, 5000, 6000], flux: [2, 4, 8] },
        ];
        return data;
    }

    it('scales the spectrum and each reference by its own median near 5,556 Angstroms', async () => {
        render(<SpectrumViewer astronomyData={starWithWindow()} loading={false} />);
        const plot = await lastPlot();
        expect(plot.data[0].y).toEqual([0.5, 0.75, 1, 2, 5]);
        expect(plot.data[1].y).toEqual([0.5, 1.5]);
        // No samples in the window: the median of the whole curve (4) is used.
        expect(plot.data[2].y).toEqual([0.5, 1, 2]);
        expect(plot.layout.yaxis.title.text ?? plot.layout.yaxis.title).toBe('Normalized flux');
    });

    it('computes the factor with a fallback and leaves missing samples alone', () => {
        expect(normalizationFactor([5500, 5600], [2, 4])).toBeCloseTo(1 / 3);
        expect(normalizationFactor([4000, 5000], [2, 6])).toBeCloseTo(1 / 4);
        expect(normalizationFactor([], [])).toBe(1);
        expect(normalizationFactor([5500], [0])).toBe(1);
        expect(scaleFlux([1, null, 2], 2)).toEqual([2, null, 4]);
    });
});

describe('click marker helpers', () => {
    it('skips samples with no brightness when snapping', () => {
        expect(nearestSampleWavelength([1, 2, 3], [1, null, 1], 2.1)).toBe(3);
        expect(nearestSampleWavelength([], [], 2)).toBeNull();
    });

    it('removes a marker within the removal distance and adds one beyond it', () => {
        expect(toggleMarker([5000], 5010, 20)).toEqual([]);
        expect(toggleMarker([5000], 5100, 20)).toEqual([5000, 5100]);
    });

    it('uses two samples or 1.5 percent of the visible axis, whichever is larger', () => {
        expect(markerRemovalDistance([100, 110, 200], [1, 1, 1], 100, 100)).toBe(20);
        expect(markerRemovalDistance([100, 110, 200], [1, 1, 1], 100, 10000)).toBe(150);
    });

    it('puts overlapping labels on different rows', () => {
        expect(assignMarkerRows([[0, 100], [50, 150], [200, 300]], 3)).toEqual([0, 1, 0]);
    });

    it('names a line only within one resolution element', () => {
        const features: any[] = [{ name: 'Hydrogen Balmer series (H-alpha)', rest_wavelength: 6563, measured_wavelength: 6563 }];
        expect(markerLabelText(6590, features, 30)).toContain('Hydrogen');
        expect(markerLabelText(6700, features, 30)).toBe('6,700 Å');
    });
});
