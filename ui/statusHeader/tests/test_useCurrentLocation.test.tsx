/**
 * @file test_useCurrentLocation.test.tsx
 * @description Tests of "Use current location": when it shows, what it fills in, and how a failure is
 * told. Every position here is made up.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { UseCurrentLocation } from '../settings/components/UseCurrentLocation';
import { callBackend } from '../../common/services/backendApi';
import { emitToast } from '../../common/utils/emitToast';

vi.mock('../../common/services/backendApi', () => ({ callBackend: vi.fn() }));
vi.mock('../../common/utils/emitToast', () => ({ emitToast: vi.fn() }));

/** Makes the backend answer. */
const answer = (available: unknown, position: unknown = { found: false }) => {
    vi.mocked(callBackend).mockImplementation((async (method: string) => (
        method === 'system:can_locate' ? available : position
    )) as never);
};

const button = () => screen.findByRole('button', { name: 'Use current location' });

describe('UseCurrentLocation', () => {
    beforeEach(() => { vi.clearAllMocks(); });

    it.each([
        ['an older backend says no', false],
        ['the computer has no location service', { available: false, reason: 'no_service' }],
    ])('is not shown when %s', async (_, sources) => {
        answer(sources);
        render(<UseCurrentLocation onFill={vi.fn()} />);
        await waitFor(() => expect(callBackend).toHaveBeenCalled());
        expect(screen.queryByRole('button')).toBeNull();
    });

    it('is off in the simulator, with a note beside it', async () => {
        answer({ available: false, reason: 'offline' });
        render(<UseCurrentLocation onFill={vi.fn()} />);
        expect(await button()).toBeDisabled();
        expect(screen.getByText('Not available in the simulator')).toBeVisible();
    });

    it('is on where the computer can be asked', async () => {
        answer({ available: true, reason: null });
        render(<UseCurrentLocation onFill={vi.fn()} />);
        expect(await button()).toBeEnabled();
        expect(screen.queryByText('Not available in the simulator')).toBeNull();
    });

    it('fills in what was found, and keeps the elevation when none is known', async () => {
        answer(true, { found: true, latitude: 10.12345678, longitude: -20.5 });
        const onFill = vi.fn();
        render(<UseCurrentLocation onFill={onFill} />);
        await userEvent.click(await button());
        await waitFor(() => expect(onFill.mock.calls).toEqual([['latitude', '10.123457'], ['longitude', '-20.5']]));
        expect(emitToast).not.toHaveBeenCalled();
    });

    it('tells a failure in the notifications and fills nothing', async () => {
        answer(true);
        const onFill = vi.fn();
        render(<UseCurrentLocation onFill={onFill} />);
        await userEvent.click(await button());
        await waitFor(() => expect(emitToast).toHaveBeenCalledWith('Location not found', 'error'));
        expect(onFill).not.toHaveBeenCalled();
    });

    it('is off while the location cannot change', async () => {
        answer(true);
        render(<UseCurrentLocation onFill={vi.fn()} disabled />);
        expect(await button()).toBeDisabled();
    });
});
