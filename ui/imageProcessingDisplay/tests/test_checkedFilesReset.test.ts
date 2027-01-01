/**
 * @fileoverview Tests which ticks in the File Browser are kept: they are cleared
 * when the user switches to another target or the camera, optic or search hides the
 * frame, and they stay while the file list is read again.
 */

import { beforeEach, describe, it, expect, vi } from 'vitest';
import { renderHook, act, waitFor } from '@testing-library/react';

const fetchTargetFilesMock = vi.fn();
const deleteFilesMock = vi.fn();
vi.mock('../../common/services/targetService', () => ({
    fetchTargetFiles: (...args: unknown[]) => fetchTargetFilesMock(...args),
}));
vi.mock('../../common/services/imaging/imageService', () => ({
    deleteFiles: (...args: unknown[]) => deleteFilesMock(...args),
}));
vi.mock('../../common/services/backendApi', () => ({ callBackend: async () => null }));
vi.mock('../../common/utils/emitToast', () => ({ emitToast: vi.fn() }));

import { useTargetFilesLogic } from '../hooks/useTargetFilesLogic';
import { createQueryClientTestWrapper } from '../../tests/queryClientTestWrapper';

/** One frame as the backend lists it. */
const frame = (name: string, camera: string, focalLength: number, date: string) => ({
    path: `/lib/${name}`, name, camera, focal_length_mm: focalLength, exposure_s: 60, filter: 'L', date,
});

/** The newest frame is a.fits (400 mm), so 400 mm is the default optic. */
const FRAMES = [
    frame('a.fits', 'ZWO', 400, '2026-11-01 21:00:00'),
    frame('b.fits', 'ZWO', 800, '2026-11-01 20:00:00'),
    frame('c.fits', 'Nikon', 400, '2026-10-01 20:00:00'),
];
const ALL_PATHS = ['/lib/a.fits', '/lib/b.fits', '/lib/c.fits'];

beforeEach(() => {
    fetchTargetFilesMock.mockReset();
    fetchTargetFilesMock.mockImplementation(async () => ({ files: FRAMES }));
    deleteFilesMock.mockReset();
});

/** Renders the hook for M 31 and waits for its frames. */
async function renderLoadedHook() {
    const rendered = renderHook(
        ({ reload, shouldFetch }: { reload: number; shouldFetch: boolean }) =>
            useTargetFilesLogic('M 31', reload, shouldFetch),
        { wrapper: createQueryClientTestWrapper().wrapper, initialProps: { reload: 0, shouldFetch: true } },
    );
    await waitFor(() => expect(rendered.result.current.allFiles).toHaveLength(3));
    return rendered;
}

/** Renders the hook, shows all optics and ticks every frame. */
async function renderAllTicked() {
    const rendered = await renderLoadedHook();
    act(() => rendered.result.current.setSelectedOptic(''));
    act(() => rendered.result.current.toggleAllFiles());
    expect(ticks(rendered.result.current)).toEqual(ALL_PATHS);
    return rendered;
}

/** The ticked paths in name order. */
const ticks = (files: ReturnType<typeof useTargetFilesLogic>) => Array.from(files.checkedFiles).sort();

describe('useTargetFilesLogic ticks of hidden frames', () => {
    it('drops the tick of a frame the optic hides, for good', async () => {
        const { result } = await renderAllTicked();

        act(() => result.current.setSelectedOptic('800'));
        expect(ticks(result.current)).toEqual(['/lib/b.fits']);

        act(() => result.current.setSelectedOptic(''));
        expect(ticks(result.current)).toEqual(['/lib/b.fits']);
    });

    it('drops the tick of a frame the camera hides, for good', async () => {
        const { result } = await renderAllTicked();

        act(() => result.current.setSelectedCamera('Nikon'));
        expect(ticks(result.current)).toEqual(['/lib/c.fits']);

        act(() => result.current.setSelectedCamera('All'));
        act(() => result.current.setSelectedOptic(''));
        expect(ticks(result.current)).toEqual(['/lib/c.fits']);
    });

    it('drops the tick of a frame the search hides, for good', async () => {
        const { result } = await renderAllTicked();

        act(() => result.current.setFileFilterText('a.fits'));
        expect(ticks(result.current)).toEqual(['/lib/a.fits']);

        act(() => result.current.setFileFilterText(''));
        expect(ticks(result.current)).toEqual(['/lib/a.fits']);
    });

    it('drops the tick when a newer frame changes the default optic', async () => {
        const { result, rerender } = await renderLoadedHook();
        act(() => result.current.toggleFile('/lib/a.fits'));
        fetchTargetFilesMock.mockImplementation(async () => ({
            files: [...FRAMES, frame('d.fits', 'ZWO', 800, '2026-11-02 21:00:00')],
        }));

        rerender({ reload: 1, shouldFetch: true });
        await waitFor(() => expect(result.current.selectedOptic).toBe('800'));

        act(() => result.current.setSelectedOptic(''));
        expect(ticks(result.current)).toEqual([]);
    });

    it('keeps the ticks while the list is read again', async () => {
        const { result, rerender } = await renderAllTicked();

        rerender({ reload: 1, shouldFetch: true });
        expect(ticks(result.current)).toEqual(ALL_PATHS);
        await waitFor(() => expect(result.current.isLoadingFiles).toBe(false));
        expect(ticks(result.current)).toEqual(ALL_PATHS);

        // Here the list is emptied for a moment and then read again.
        rerender({ reload: 1, shouldFetch: false });
        expect(result.current.allFiles).toEqual([]);
        expect(ticks(result.current)).toEqual([]);
        rerender({ reload: 1, shouldFetch: true });
        await waitFor(() => expect(result.current.allFiles).toHaveLength(3));
        expect(ticks(result.current)).toEqual(ALL_PATHS);
    });

    it('does not tick a set-aside frame, and "all" still unticks', async () => {
        const { result } = await renderLoadedHook();
        act(() => result.current.setSelectedOptic(''));
        const shown = [...result.current.filteredFiles, { ...result.current.allFiles[0], path: '/lib/_excluded/e.fits' }];

        act(() => result.current.toggleAllFiles(shown));
        expect(ticks(result.current)).toEqual(ALL_PATHS);

        act(() => result.current.toggleAllFiles(shown));
        expect(ticks(result.current)).toEqual([]);
    });

    it('deletes exactly the files an open dialog names', async () => {
        deleteFilesMock.mockResolvedValue({ token: 't1', files: ['/lib/a.fits'], failed: [] });
        const { result } = await renderLoadedHook();
        act(() => result.current.toggleFile('/lib/a.fits'));
        await act(async () => { await result.current.handleRequestDeleteFiles(Array.from(result.current.checkedFiles)); });

        act(() => result.current.setFileFilterText('c.fits'));
        await act(async () => { result.current.fileDeleteDialog.onConfirm(); });

        expect(deleteFilesMock).toHaveBeenLastCalledWith(['/lib/a.fits'], 'M 31', 't1');
    });
});

describe('useTargetFilesLogic ticked frames', () => {
    /** Ticked frames from M 31 must not carry over to M 57. */
    it('clears the ticked frames when the target changes', async () => {
        const { result, rerender } = renderHook(
            ({ target }: { target: string }) => useTargetFilesLogic(target, 0),
            { wrapper: createQueryClientTestWrapper().wrapper, initialProps: { target: 'M 31' } },
        );
        await waitFor(() => expect(result.current.allFiles).toHaveLength(3));
        act(() => { result.current.toggleFile('/lib/a.fits'); });
        expect(result.current.checkedFiles.size).toBe(1);

        rerender({ target: 'M 57' });

        expect(result.current.checkedFiles.size).toBe(0);
    });

    /** Re-rendering with the same target keeps the ticks. */
    it('keeps the ticked frames while the target stays the same', async () => {
        const { result, rerender } = renderHook(
            ({ target }: { target: string }) => useTargetFilesLogic(target, 0),
            { wrapper: createQueryClientTestWrapper().wrapper, initialProps: { target: 'M 31' } },
        );
        await waitFor(() => expect(result.current.allFiles).toHaveLength(3));
        act(() => { result.current.toggleFile('/lib/a.fits'); });

        rerender({ target: 'M 31' });

        expect(result.current.checkedFiles.size).toBe(1);
    });
});
