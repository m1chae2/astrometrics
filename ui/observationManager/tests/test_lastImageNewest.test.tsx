/**
 * @file test_lastImageNewest.test.tsx
 * @description The Last Image follows the newest picture, leaves the one on screen alone while it is still
 * the newest, and says its target, filter, exposure and age. With no picture from tonight it shows nothing.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ImageRow } from '../ImageRow';
import { LastImageViewer } from '../LastImageViewer';
import { lastImageFacts, lastImageLine } from '../lastImageFacts';
import { callBackend } from '../../common/services/backendApi';
import { fetchFitsFileByPath } from '../../common/services/imaging/imageService';

const app = vi.hoisted(() => ({
    handlers: [] as ((action: string) => void)[],
    /** The picture the backend answers with. */
    newest: { path: 'a.fits', image: 'data:,a' },
    /** True when the backend has no picture from tonight. */
    isNone: false,
    /** When the backend says the night of the picture ends. */
    tonightUntil: '2999-01-01T00:00:00Z',
    reads: 0,
    /** True to keep the next answer back, so the screen can be looked at while a read is under way. */
    isHeld: false,
    release: () => undefined as void,
    /** What the picture viewer was given at each draw. */
    drawn: [] as { imageUrl: string | null; imageBlob: Blob | null; loading: boolean }[],
}));
vi.mock('../../common/utils/socketClient', () => ({
    socketClient: {
        on: (_: string, handler: (action: string) => void) => { app.handlers.push(handler); },
        off: (_: string, handler: (action: string) => void) => {
            app.handlers = app.handlers.filter((known) => known !== handler);
        },
    },
}));
vi.mock('../../common/fitsViewer/FitsRenderer', () => ({
    FitsRenderer: (props: (typeof app.drawn)[number]) => {
        app.drawn.push({ imageUrl: props.imageUrl, imageBlob: props.imageBlob, loading: props.loading });
        return null;
    },
}));
vi.mock('../../common/services/backendApi', () => ({ callBackend: vi.fn() }));
vi.mock('../../common/services/imaging/imageService', () => ({
    fetchFitsFileByPath: vi.fn(() => Promise.resolve(new Blob(['fits']))),
    fetchLastImage: () => {
        app.reads += 1;
        const answer = {
            id: 'M_81', image_data: app.newest.image, path: app.newest.path, min: 0, max: 1,
            tonight_until: app.tonightUntil,
            headers: [{ key: 'OBJECT', value: 'M 81' }, { key: 'EXPTIME', value: '30.0' }],
        };
        if (app.isNone) return Promise.resolve(null);
        if (!app.isHeld) return Promise.resolve(answer);
        return new Promise((resolve) => { app.release = () => resolve(answer); });
    },
}));

const EVENTS = ['library:picture_arrived', 'library:frames_updated'];
/** Sends an event of the backend to everyone who listens. */
const send = (event: string) => act(async () => { app.handlers.forEach((handler) => handler(event)); });
const onScreen = () => app.drawn[app.drawn.length - 1];
/** Lets the reads of the backend finish. */
const settle = () => act(() => new Promise<void>((resolve) => { setTimeout(resolve, 10); }));

/** Draws the panel and waits for its first picture. */
const show = async () => {
    const onPicture = vi.fn();
    render(<LastImageViewer onPicture={onPicture} />);
    await act(async () => undefined);
    expect(onScreen()).toEqual({ imageUrl: 'data:,a', imageBlob: null, loading: false });
    return onPicture;
};

describe('Last Image', () => {
    beforeEach(() => {
        app.handlers = [];
        app.newest = { path: 'a.fits', image: 'data:,a' };
        app.isNone = false;
        app.tonightUntil = '2999-01-01T00:00:00Z';
        app.reads = 0;
        app.isHeld = false;
        app.drawn = [];
        vi.mocked(fetchFitsFileByPath).mockClear();
    });

    it.each(EVENTS)('changes nothing on screen when %s finds the same picture', async (event) => {
        await show();
        const before = onScreen();
        app.drawn = [];
        app.isHeld = true;
        await send(event);
        expect(app.reads).toBe(2);
        await act(async () => { app.release(); });
        expect(app.drawn.filter((draw) => draw.loading || draw.imageUrl !== before.imageUrl)).toEqual([]);
        expect(screen.getByText('M 81 · 30 s')).toBeInTheDocument();
    });

    it.each(EVENTS)('loads a newer picture on %s', async (event) => {
        const onPicture = await show();
        app.newest = { path: 'b.fits', image: 'data:,b' };
        await send(event);
        expect(onScreen()).toEqual({ imageUrl: 'data:,b', imageBlob: null, loading: false });
        expect(onPicture).toHaveBeenLastCalledWith('b.fits');
    });

    it('shows nothing without a picture from tonight, and the first one that comes', async () => {
        app.isNone = true;
        const onPicture = vi.fn();
        const { container } = render(<LastImageViewer onPicture={onPicture} />);
        await act(async () => undefined);
        expect(app.drawn).toEqual([]);
        expect(onPicture).toHaveBeenLastCalledWith(null);
        expect(container.querySelector('.last-image-viewer__container')).toBeEmptyDOMElement();
        expect(container.querySelector('.last-image-viewer__footer')).toBeNull();
        app.isNone = false;
        await send('library:picture_arrived');
        expect(onScreen()).toEqual({ imageUrl: 'data:,a', imageBlob: null, loading: false });
    });

    it('takes the picture off when its night is over', async () => {
        app.tonightUntil = new Date(Date.now() + 500).toISOString();
        const onPicture = await show();
        await act(() => new Promise<void>((resolve) => { setTimeout(resolve, 1200); }));
        expect(screen.queryByText('M 81 · 30 s')).not.toBeInTheDocument();
        expect(onPicture).toHaveBeenLastCalledWith(null);
    });

    it('tells the new place of a moved file without drawing it again', async () => {
        const onPicture = await show();
        app.drawn = [];
        app.newest = { path: 'sorted/a.fits', image: 'data:,a' };
        await send('library:frames_updated');
        expect(onPicture).toHaveBeenLastCalledWith('sorted/a.fits');
        expect(app.drawn.filter((draw) => draw.loading || draw.imageUrl !== 'data:,a')).toEqual([]);
    });

    it('loads again when the display mode changes, and keeps that file on a later event', async () => {
        await show();
        fireEvent.click(screen.getByRole('button', { name: 'Display: Auto Stretch' }));
        await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Linear' })); });
        expect(app.reads).toBe(2);
        const linear = onScreen();
        expect(linear.imageBlob).not.toBeNull();
        await send('library:frames_updated');
        expect(onScreen().imageBlob).toBe(linear.imageBlob);
        expect(fetchFitsFileByPath).toHaveBeenCalledTimes(1);
    });

    it('lets Image Quality show its values once the same picture is measured', async () => {
        vi.mocked(callBackend).mockResolvedValue({ path: 'a.fits' } as never);
        render(<QueryClientProvider client={new QueryClient()}><ImageRow /></QueryClientProvider>);
        await settle();
        expect(callBackend).toHaveBeenCalledTimes(1);
        vi.mocked(callBackend).mockResolvedValue({ path: 'a.fits', verdict: 'good' } as never);
        await send('library:frames_updated');
        await send('quality:measured');
        await settle();
        expect(screen.getByText('Good')).toBeInTheDocument();
    });

    it('counts the age from the end of the exposure', () => {
        const facts = lastImageFacts([
            { key: 'DATE-OBS', value: '2026-12-25T04:00:00' }, { key: 'EXPTIME', value: '30' },
        ], 'M_81');
        expect(lastImageLine(facts, Date.parse('2026-12-25T04:00:42Z'))).toBe('M_81 · 30 s · 12 s ago');
    });
});
