/**
 * @file test_lastImageNewest.test.tsx
 * @description The Last Image follows the newest picture, and says its target, filter, exposure and age.
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import { LastImageViewer } from '../LastImageViewer';
import { lastImageFacts, lastImageLine } from '../lastImageFacts';

const app = vi.hoisted(() => ({ handlers: [] as ((action: string) => void)[], reads: 0 }));
vi.mock('../../common/utils/socketClient', () => ({
    socketClient: {
        on: (_: string, handler: (action: string) => void) => { app.handlers.push(handler); },
        off: () => undefined,
    },
}));
vi.mock('../../common/fitsViewer/FitsRenderer', () => ({ FitsRenderer: () => null }));
vi.mock('../../common/services/imaging/imageService', () => ({
    fetchFitsFileByPath: vi.fn(),
    fetchLastImage: () => {
        app.reads += 1;
        return Promise.resolve({
            id: 'M_81', image_data: 'data:,', path: 'a.fits', min: 0, max: 1,
            headers: [{ key: 'OBJECT', value: `M 81 read ${app.reads}` }, { key: 'EXPTIME', value: '30.0' }],
        });
    },
}));

describe('Last Image', () => {
    it('reads again when new frames arrive', async () => {
        render(<LastImageViewer />);
        expect(await screen.findByText('M 81 read 1 · 30 s')).toBeInTheDocument();
        await act(async () => { app.handlers[app.handlers.length - 1]?.('library:frames_updated'); });
        expect(await screen.findByText('M 81 read 2 · 30 s')).toBeInTheDocument();
    });

    it('counts the age from the end of the exposure', () => {
        const facts = lastImageFacts([
            { key: 'DATE-OBS', value: '2026-12-25T04:00:00' }, { key: 'EXPTIME', value: '30' },
        ], 'M_81');
        expect(lastImageLine(facts, Date.parse('2026-12-25T04:00:42Z'))).toBe('M_81 · 30 s · 12 s ago');
    });
});
