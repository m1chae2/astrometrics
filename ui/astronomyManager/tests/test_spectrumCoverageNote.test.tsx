/**
 * @fileoverview Checks the Spectrum panel's coverage note. The note must give
 * the wavelength range the plot really draws: wavelengths whose brightness is
 * missing (no camera response there) are not drawn, so they are not counted.
 */

import { render, screen } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';

vi.mock('../../common/components/plotting/BasePlot', () => ({
    /** Stands in for the Plotly chart, which the note does not need. */
    BasePlot: () => null,
}));

import { SpectrumViewer } from '../components/SpectrumViewer';

describe('Spectrum coverage note', () => {
    /** The note's range skips the ends where the brightness is missing. */
    it('states the range that has brightness, not the whole measured range', () => {
        const astronomyData = {
            wavelength: [3809, 4204, 6000, 7998, 10004],
            spectrumFlux: [null, 1.0, 0.9, 1.1, Number.NaN],
            spectroscopy: {
                features: [],
                requestedWavelengthRangeAngstrom: [3800, 10723],
                wavelengthsAngstrom: [3809, 4204, 6000, 7998, 10004],
            },
        } as any;
        render(<SpectrumViewer astronomyData={astronomyData} loading={false} />);
        expect(screen.getByText(/^Shown 4,204-7,998 Å of the 3,800-10,723 Å requested;/)).toBeTruthy();
    });

    /** No note when the plot covers the whole requested range. */
    it('shows no note when the whole range is drawn', () => {
        const astronomyData = {
            wavelength: [3800, 7000, 10723],
            spectrumFlux: [1.0, 0.9, 1.1],
            spectroscopy: { features: [], requestedWavelengthRangeAngstrom: [3800, 10723] },
        } as any;
        render(<SpectrumViewer astronomyData={astronomyData} loading={false} />);
        expect(screen.queryByText(/requested;/)).toBeNull();
    });
});
