/**
 * @file test_imageQualityPanel.test.tsx
 * @description Tests of the Image Quality panel beside Last Image.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ImageQualityPanel } from '../ImageQualityPanel';
import { callBackend } from '../../common/services/backendApi';
import { BackendError } from '../../common/services/backendError';

vi.mock('../../common/services/backendApi', () => ({ callBackend: vi.fn() }));

const panel = (picture: string | null, queries: QueryClient) => (
    <QueryClientProvider client={queries}><ImageQualityPanel picture={picture} /></QueryClientProvider>
);
const values = () => screen.getAllByRole('definition').map((item) => item.textContent);

const good = {
    path: '/a.fits', verdict: 'good', star_width_arcsec: 3.42, drift_px: 1.2,
    saturated_stars_percent: 11, saturated_stars_is_off: true, camera_noise_percent: null,
};

describe('ImageQualityPanel', () => {
    beforeEach(() => { vi.mocked(callBackend).mockReset(); });

    it('shows the values of the picture, says which is off, and the word on it', async () => {
        vi.mocked(callBackend).mockResolvedValue(good as never);
        render(panel('/a.fits', new QueryClient()));
        expect(await screen.findByText('Good')).toBeInTheDocument();
        expect(values()).toEqual(['3.4″', '1.2 px', '11%, off', '–']);
    });

    it.each([
        ['good', 'Good', 'ok'], ['clouded', 'Clouds', 'warning'], ['trailed', 'Trailed', 'warning'],
        ['out_of_focus', 'Out of focus', 'warning'], ['drifting', 'Drifting', 'warning'],
    ])('writes the library\'s word %s as %s', async (verdict, word, status) => {
        vi.mocked(callBackend).mockResolvedValue({ ...good, verdict } as never);
        render(panel('/a.fits', new QueryClient()));
        const chip = await screen.findByText(word);
        expect(chip.closest(`[class*="${status}"]`)).not.toBeNull();
    });

    it('never shows one picture\'s values beside another', async () => {
        vi.mocked(callBackend).mockResolvedValue(good as never);
        const queries = new QueryClient();
        const { rerender } = render(panel('/a.fits', queries));
        await screen.findByText('Good');
        rerender(panel('/b.fits', queries));
        await waitFor(() => expect(callBackend).toHaveBeenCalledTimes(2));
        expect(values()).toEqual(['–', '–', '–', '–']);
        expect(screen.queryByText('Good')).not.toBeInTheDocument();
    });

    it('says Processing until the new picture has its values', async () => {
        vi.mocked(callBackend).mockResolvedValue({ path: '/a.fits', is_spectral: false } as never);
        const queries = new QueryClient();
        const { rerender } = render(panel('/a.fits', queries));
        await waitFor(() => expect(callBackend).toHaveBeenCalledTimes(1));
        expect(screen.getByText('Processing')).toBeInTheDocument();
        vi.mocked(callBackend).mockResolvedValue({
            path: '/b.fits', is_spectral: true, spectrum_brightness_percent: 65,
        } as never);
        rerender(panel('/b.fits', queries));
        expect(screen.getByText('Processing')).toBeInTheDocument();
        expect(await screen.findByText('65%')).toBeInTheDocument();
        expect(screen.queryByText('Processing')).not.toBeInTheDocument();
        // The rows of a spectrum stay while the next picture is measured.
        vi.mocked(callBackend).mockResolvedValue({ path: '/c.fits', is_spectral: false } as never);
        rerender(panel('/c.fits', queries));
        expect(screen.getByText('Processing')).toBeInTheDocument();
        expect(screen.getByText('Spectrum brightness')).toBeInTheDocument();
    });

    it('stops saying Processing for a picture that is never measured, and says nothing without one', () => {
        vi.useFakeTimers();
        try {
            vi.mocked(callBackend).mockResolvedValue({ path: '/dark.fits' } as never);
            const queries = new QueryClient();
            const { rerender } = render(panel(null, queries));
            expect(screen.queryByText('Processing')).not.toBeInTheDocument();
            rerender(panel('/dark.fits', queries));
            expect(screen.getByText('Processing')).toBeInTheDocument();
            act(() => { vi.advanceTimersByTime(60_000); });
            expect(screen.queryByText('Processing')).not.toBeInTheDocument();
        } finally {
            vi.useRealTimers();
        }
    });

    it('stays empty for a dark, which has no stars to measure', async () => {
        vi.mocked(callBackend).mockResolvedValue({ path: '/dark.fits', is_measurable: false } as never);
        render(panel('/dark.fits', new QueryClient()));
        await waitFor(() => expect(screen.queryByText('Processing')).not.toBeInTheDocument());
        expect(values()).toEqual(['–', '–', '–', '–']);
    });

    it('asks a backend without the method only once, and shows dashes', async () => {
        vi.mocked(callBackend).mockRejectedValue(new BackendError({ code: 'not_found', message: 'no method' }));
        const queries = new QueryClient();
        const { rerender } = render(panel('/a.fits', queries));
        await waitFor(() => expect(callBackend).toHaveBeenCalledTimes(1));
        await new Promise((resolve) => setTimeout(resolve, 20));
        rerender(panel('/b.fits', queries));
        expect(values()).toEqual(['–', '–', '–', '–']);
        expect(callBackend).toHaveBeenCalledTimes(1);
    });
});
