/**
 * @file test_useTargetActions.test.tsx
 * @description Tests the delete window of a target: it lists what goes, then deletes with the list's token.
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { useTargetActions } from '../hooks/useTargetActions';
import { callBackend } from '../services/backendApi';

const setSelectedTarget = vi.fn();
vi.mock('../services/backendApi', () => ({ callBackend: vi.fn() }));
vi.mock('../context/TargetContext', () => ({
    useTargetContext: () => ({
        selectedTarget: 'M 57', setSelectedTarget, pendingTarget: '', setPendingTarget: vi.fn(),
        catalogId: '', commonName: '', invalidate: vi.fn(),
    }),
}));

/** Shows the delete window the way the views do. */
function DeleteView() {
    const { requestDeleteTarget, deleteDialog } = useTargetActions();
    return (
        <>
            <button type="button" onClick={requestDeleteTarget}>Open</button>
            <ConfirmDialog {...deleteDialog} />
        </>
    );
}

/** Clicks a button and lets the answer arrive. */
async function click(name: string): Promise<void> {
    await act(async () => { fireEvent.click(screen.getByRole('button', { name })); });
}

describe('the delete window of a target', () => {
    beforeEach(() => {
        vi.mocked(callBackend).mockReset();
        setSelectedTarget.mockReset();
    });

    it('lists the results first and deletes them with the token of that list', async () => {
        vi.mocked(callBackend)
            .mockResolvedValueOnce({
                deleted: false, token: 't1', failed: [], files: ['/s/M_57.fits'],
                counts: [{ kind: 'target', count: 1 }, { kind: 'stack', count: 1 }, { kind: 'spectrum', count: 3 }],
            })
            .mockResolvedValueOnce({ deleted: true, token: null, counts: [], files: [], failed: [] });
        render(<DeleteView />);
        await click('Open');
        expect(screen.getByText(/frame files stay on your disk/)).toBeTruthy();
        expect(callBackend).not.toHaveBeenCalled();

        await click('Delete');
        expect(screen.getByText(/1 target, 1 stack, 3 spectra/)).toBeTruthy();
        expect(screen.getByText('/s/M_57.fits')).toBeTruthy();
        expect(setSelectedTarget).not.toHaveBeenCalled();

        await click('Delete all of this');
        expect(callBackend).toHaveBeenLastCalledWith('target:delete', { target_id: 'M 57', token: 't1' });
        await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
        expect(setSelectedTarget).toHaveBeenCalledWith('');
    });

    it('keeps the target selected when some files could not be deleted', async () => {
        vi.mocked(callBackend).mockResolvedValueOnce({
            deleted: true, token: null, counts: [], files: [], failed: [{ path: '/s/a.fits', reason: 'in use' }],
        });
        render(<DeleteView />);
        await click('Open');
        await click('Delete');
        expect(setSelectedTarget).not.toHaveBeenCalled();
    });
});
