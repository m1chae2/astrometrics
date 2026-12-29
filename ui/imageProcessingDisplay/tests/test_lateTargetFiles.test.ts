/**
 * @fileoverview Tests that a late answer for the target shown before never fills the screen of the
 * target shown now, so View, Analyze and Delete always act on the target that is named.
 */

import { describe, it, expect, vi } from 'vitest';
import { renderHook, act, waitFor } from '@testing-library/react';

/** The answers still to give, by target. */
const pending = vi.hoisted(() => new Map<string, (answer: unknown) => void>());

vi.mock('../../common/services/targetService', () => ({
    fetchTargetFiles: vi.fn((targetId: string) => new Promise((resolve) => { pending.set(targetId, resolve); })),
}));
vi.mock('../../common/services/imaging/imageService', () => ({ deleteFiles: vi.fn() }));
vi.mock('../../common/utils/emitToast', () => ({ emitToast: vi.fn() }));

import { useTargetFilesLogic } from '../hooks/useTargetFilesLogic';
import { createQueryClientTestWrapper } from '../../tests/queryClientTestWrapper';

/** Makes the answer the backend gives for a target with one stack and one frame. */
const answerFor = (name: string) => ({
    files: [{ path: `/lib/${name}.fits`, name: `${name}.fits`, camera: 'ZWO', filter: 'L', date: '2026-11-04' }],
    stacks: [{ stacked_image: `/lib/${name}_stack.fits`, is_spectrum: false }],
});

describe('useTargetFilesLogic late answers', () => {
    /** The user picks M 101, then M 31 at once; the M 101 answer comes last. */
    it('keeps the stacks of the target on screen when an older answer arrives last', async () => {
        const { result, rerender } = renderHook(
            ({ target }) => useTargetFilesLogic(target, 0),
            { initialProps: { target: 'M 101' }, wrapper: createQueryClientTestWrapper().wrapper },
        );
        await waitFor(() => expect(pending.has('M 101')).toBe(true));
        rerender({ target: 'M 31' });
        await waitFor(() => expect(pending.has('M 31')).toBe(true));
        await act(async () => { pending.get('M 31')?.(answerFor('M31')); });
        await act(async () => { pending.get('M 101')?.(answerFor('M101')); });
        expect(result.current.stacks.map((stack) => stack.stacked_image)).toEqual(['/lib/M31_stack.fits']);
        expect(result.current.allFiles.map((file) => file.name)).toEqual(['M31.fits']);
    });
});
