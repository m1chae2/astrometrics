/**
 * @file test_addTargetBox.test.tsx
 * @description Tests of the box of the Add Target button.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AddTargetBox } from '../AddTargetBox';
import { callBackend } from '../../common/services/backendApi';

vi.mock('../../common/services/backendApi', () => ({ callBackend: vi.fn() }));
vi.mock('../../common/hooks/useTargetListLogic', async () => {
    const { useState } = await import('react');
    return {
        useTargetListLogic: () => {
            const [filterText, setFilterText] = useState('');
            const items = [{ id: 'M_31', label: 'M 31' }].filter(
                (item) => item.label.replace(' ', '').toLowerCase().includes(filterText.replace(' ', '').toLowerCase())
            );
            return { items, filterText, setFilterText, isLoading: false, isError: false, refetchTargets: vi.fn() };
        },
    };
});

/** Shows the box and types a name. */
const type = async (name: string) => {
    const props = { onPick: vi.fn(), onCreate: vi.fn().mockResolvedValue(undefined), onClose: vi.fn() };
    render(<AddTargetBox {...props} />);
    await userEvent.type(screen.getByRole('searchbox', { name: 'Target name' }), name);
    return props;
};

describe('AddTargetBox', () => {
    beforeEach(() => { vi.mocked(callBackend).mockReset(); });

    it('offers no new entry for a name the library lists, and Enter picks it', async () => {
        const props = await type('m31{Enter}');
        expect(props.onPick).toHaveBeenCalledWith('M_31');
        expect(callBackend).not.toHaveBeenCalled();
    });

    it('looks nothing up while typing, and adds a name whose position is known', async () => {
        vi.mocked(callBackend).mockResolvedValue({ target_id: null, found: true } as never);
        const props = await type('NGC 891');
        expect(callBackend).not.toHaveBeenCalled();
        await userEvent.click(screen.getByRole('button', { name: 'NGC 891 New' }));
        await waitFor(() => expect(props.onCreate).toHaveBeenCalledWith('NGC 891'));
    });

    it('opens the library target a second name means, and adds nothing', async () => {
        vi.mocked(callBackend).mockResolvedValue({ target_id: 'M_31', found: true } as never);
        const props = await type('Andromeda{Enter}');
        await waitFor(() => expect(props.onPick).toHaveBeenCalledWith('M_31'));
        expect(props.onCreate).not.toHaveBeenCalled();
    });

    it('asks for the coordinates only when the name is not found', async () => {
        vi.mocked(callBackend).mockResolvedValue({ target_id: null, found: false } as never);
        const props = await type('My field{Enter}');
        expect(await screen.findByText('Not found. Enter its coordinates.')).toBeInTheDocument();
        const add = screen.getByRole('button', { name: 'Add Target' });
        expect(add).toBeDisabled();
        await userEvent.type(screen.getByRole('textbox', { name: 'RA' }), '05h 35m 17s');
        await userEvent.type(screen.getByRole('textbox', { name: 'Dec' }), '-05d 23m 28s');
        await userEvent.click(add);
        await waitFor(() => expect(props.onCreate).toHaveBeenCalledWith('My field', '05h 35m 17s', '-05d 23m 28s'));
    });

    it('offers to try again when the lookup fails', async () => {
        vi.mocked(callBackend).mockRejectedValue(new Error('no answer'));
        const props = await type('NGC 891{Enter}');
        expect(await screen.findByRole('button', { name: 'NGC 891 Try again' })).toBeInTheDocument();
        expect(props.onCreate).not.toHaveBeenCalled();
    });
});
