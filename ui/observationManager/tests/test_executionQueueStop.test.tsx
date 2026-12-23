/**
 * @file test_executionQueueStop.test.tsx
 * @description Tests of Pause Session and Stop Session in the Execution Queue strip: Pause calls
 * the pause service, Stop asks whether to stop the exposures or to park the telescope, keeps the
 * session when the user cancels, and shows a refusal as an alert. While Ekos controls the
 * equipment, neither button is there.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ExecutionQueue } from '../ExecutionQueue';
import { pauseImagingSession, stopImagingSession } from '../../common/services/sequencerService';

vi.mock('../../common/services/sequencerService', () => ({
    beginImagingSession: vi.fn(),
    pauseImagingSession: vi.fn(),
    stopImagingSession: vi.fn(),
}));
const availability = vi.hoisted(() => ({ mount: true, camera: true }));
vi.mock('../../common/hooks/useCommandAvailability', () => ({
    useCommandAvailability: () => ({
        canCommand: availability.mount, reason: 'Ekos controls the equipment.', delegations: [], isChecking: false,
        canCommandCapability: () => availability.camera, reasonForCapability: () => 'No command of the camera.',
    }),
}));

/** Renders an empty strip; Pause and Stop do not depend on the queue. */
function renderStrip() {
    render(<ExecutionQueue tonight={null} onRemove={vi.fn()} onEdit={vi.fn()} onReorder={vi.fn()} />);
}

/** Opens the Stop Session dialog and returns it. */
async function openStopDialog() {
    await userEvent.click(screen.getByRole('button', { name: 'Stop Session' }));
    return screen.getByRole('dialog', { name: 'Stop Session' });
}

describe('ExecutionQueue pause and stop', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        availability.mount = true;
        availability.camera = true;
    });

    it('pauses the session when Pause Session is clicked', async () => {
        vi.mocked(pauseImagingSession).mockResolvedValue(undefined);
        renderStrip();
        await userEvent.click(screen.getByRole('button', { name: 'Pause Session' }));
        expect(pauseImagingSession).toHaveBeenCalledTimes(1);
    });

    it.each([['Stop Exposures', false], ['Park Telescope', true]])('asks how to stop, and does it for %s', async (label, park) => {
        vi.mocked(stopImagingSession).mockResolvedValue(undefined);
        renderStrip();
        const dialog = await openStopDialog();
        expect(stopImagingSession).not.toHaveBeenCalled();
        expect(dialog).toHaveTextContent('Pictures not yet taken stay planned');
        await userEvent.click(within(dialog).getByRole('button', { name: label }));
        expect(vi.mocked(stopImagingSession).mock.calls).toEqual([[park]]);
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('keeps the session when the user cancels', async () => {
        renderStrip();
        await openStopDialog();
        await userEvent.click(screen.getByRole('button', { name: 'Keep Imaging' }));
        expect(stopImagingSession).not.toHaveBeenCalled();
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('shows a refused pause, stop or park as an alert', async () => {
        vi.mocked(stopImagingSession).mockRejectedValue(new Error('not safe'));
        vi.mocked(pauseImagingSession).mockRejectedValue(new Error('no session'));
        renderStrip();
        await userEvent.click(screen.getByRole('button', { name: 'Pause Session' }));
        expect(await screen.findByRole('alert')).toHaveTextContent('Could not pause the imaging session: no session');
        await openStopDialog();
        await userEvent.click(screen.getByRole('button', { name: 'Stop Exposures' }));
        expect(await screen.findByRole('alert')).toHaveTextContent('Could not stop the imaging session: not safe');
        await openStopDialog();
        await userEvent.click(screen.getByRole('button', { name: 'Park Telescope' }));
        expect(await screen.findByRole('alert')).toHaveTextContent('Could not park the telescope: not safe');
    });

    it.each([[false, false], [true, false]])('has no Pause and no Stop without command (mount %s, camera %s)', (mount, camera) => {
        availability.mount = mount;
        availability.camera = camera;
        renderStrip();
        expect(screen.queryByRole('button', { name: 'Pause Session' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Stop Session' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Start Imaging Session' })).toBeDisabled();
    });
});
