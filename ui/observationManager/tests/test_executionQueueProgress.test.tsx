/**
 * @file test_executionQueueProgress.test.tsx
 * @description Tests of the Execution Queue strip's progress for tonight's package: the frame
 * progress bar, the "Imaging now" chip and `aria-current="step"`, the status words, the "as of"
 * time, the progress loading and error states, and the Checklist dialog (ticks, empty state, focus
 * returning to the button).
 */
import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ExecutionQueue } from '../ExecutionQueue';
import { formatTotalTime } from '../ImagingCard';
import { isPlanFixed } from '../observationModel';
import { beginImagingSession } from '../../common/services/sequencerService';
import { FilterType, FrameType, Observation, ObservationPackage } from '../../common/types/backendTypes';

vi.mock('../../common/services/sequencerService', () => ({ beginImagingSession: vi.fn() }));

/** What the mocked policy answers; tests change it. */
const availability = vi.hoisted(() => ({ canCommand: true, reason: 'Checking whether Ekos is in control…' }));
vi.mock('../../common/hooks/useCommandAvailability', () => ({
    useCommandAvailability: () => ({ ...availability, delegations: [], isChecking: false, canCommandCapability: () => availability.canCommand, reasonForCapability: () => availability.reason }),
}));

/** Builds an observation of tonight with some of its pictures captured. */
const observation = (id: string, targetId: string, requested: number, captured: number, status: string, reason = ''): Observation => ({
    id, target_id: targetId, status, reason, night: '2026-10-25',
    plan: {
        exposures: [{ frameType: FrameType.LIGHT, filter: FilterType.L, count: requested, exposureS: 60 }],
        exposure_s: requested * 60,
    },
    captured: captured === 0 ? null : {
        frame_count: captured, frames_excluded: 0, exposure_s: captured * 60, planned_fraction: captured / requested,
        started_at: '2026-10-25T21:00:00Z', ended_at: '2026-10-25T22:00:00Z',
    },
});

const observations = [
    observation('e1', 'M 81', 20, 12, 'running', 'A picture arrived a few minutes ago.'),
    observation('e2', 'M 13', 10, 0, 'planned'),
    observation('e3', 'M 57', 5, 5, 'complete', 'Every planned exposure was taken.'),
    observation('e4', 'M 51', 5, 0, 'incomplete', 'Camera offline. 0 of 5 exposures were taken.'),
];

const tonight: ObservationPackage = {
    id: 's1', night: '2026-10-25', configuration_id: 'c', status: 'running', revision: 3, observations,
    checklist: [
        { itemId: 'c1', rule: 'flat_residual', label: 'Take new flats', createdAt: '2026-10-25T01:00:00Z' },
        { itemId: 'c2', rule: 'bias_old', label: 'Retake the old biases', createdAt: '2026-10-25T01:00:00Z', tickedAt: '2026-10-25T02:00:00Z' },
    ],
};

/** Renders the strip with defaults that tests override. */
function renderQueue(overrides: Partial<React.ComponentProps<typeof ExecutionQueue>> = {}) {
    const props: React.ComponentProps<typeof ExecutionQueue> = {
        tonight, readAt: new Date(2026, 9, 25, 22, 41).getTime(), onRemove: vi.fn(), onEdit: vi.fn(), onReorder: vi.fn(),
        onTickChecklistItem: vi.fn(),
        ...overrides,
    };
    render(<ExecutionQueue {...props} />);
    return props;
}

describe('ExecutionQueue progress', () => {
    it('shows "12 of 20 frames" and marks the observation being taken', () => {
        renderQueue();
        const bar = screen.getByRole('progressbar', { name: 'Frames captured for M 81' });
        expect(bar).toHaveAttribute('aria-valuetext', '12 of 20 frames');
        expect(screen.getByText('12 of 20 frames')).toBeInTheDocument();
        const imagingCard = screen.getByText('M 81').closest('.imaging-card') as HTMLElement;
        expect(imagingCard).toHaveAttribute('aria-current', 'step');
        expect(within(imagingCard).getByText('Imaging now')).toBeInTheDocument();
        expect(screen.getAllByText('Imaging now')).toHaveLength(1);
        const otherCard = screen.getByText('M 13').closest('.imaging-card') as HTMLElement;
        expect(otherCard).not.toHaveAttribute('aria-current');
    });

    it('shows a status word on every other card, and why one is incomplete', () => {
        renderQueue();
        expect(within(screen.getByText('M 13').closest('.imaging-card') as HTMLElement).getByText('Planned')).toBeInTheDocument();
        expect(within(screen.getByText('M 57').closest('.imaging-card') as HTMLElement).getByText('Complete')).toBeInTheDocument();
        expect(within(screen.getByText('M 51').closest('.imaging-card') as HTMLElement).getByText('Incomplete')).toBeInTheDocument();
        expect(screen.getByText(/Camera offline/)).toBeInTheDocument();
        expect(screen.queryByText('Every planned exposure was taken.')).not.toBeInTheDocument();
    });

    it('says that taken pictures still have to be downloaded, and locks the plan', () => {
        const waiting = observation('e5', 'M 82', 5, 0, 'planned', 'Waiting for download. The app took 5 pictures that are not in the library yet.');
        renderQueue({ tonight: { ...tonight, observations: [waiting] } });
        const card = screen.getByText('M 82').closest('.imaging-card') as HTMLElement;
        expect(within(card).getByText('Waiting for download')).toBeInTheDocument();
        expect(within(card).queryByText('Planned')).not.toBeInTheDocument();
        expect(isPlanFixed(waiting)).toBe(true);
    });

    it('puts no live region on the cards', () => {
        renderQueue();
        expect(document.querySelector('.imaging-card [aria-live]')).toBeNull();
    });

    it('shows when the package was read', () => {
        renderQueue();
        expect(screen.getByText(/^as of \d{1,2}:41/)).toBeInTheDocument();
    });

    it('shows no progress bar for an observation that asks for no pictures of the sky', () => {
        renderQueue({ tonight: { ...tonight, observations: [{ ...observations[1], plan: { exposures: [] } }] } });
        expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    });

    it('shows the same target twice, each card with its own frames', () => {
        renderQueue({ tonight: { ...tonight, observations: [observations[2], observation('e5', 'M 57', 20, 12, 'planned')] } });
        expect(screen.getAllByText('M 57')).toHaveLength(2);
        expect(screen.getByText('5 of 5 frames')).toBeInTheDocument();
        expect(screen.getByText('12 of 20 frames')).toBeInTheDocument();
    });

    it('shows the loading and error states of the progress read', async () => {
        const onRetry = vi.fn();
        const { unmount } = render(
            <ExecutionQueue tonight={null} onRemove={vi.fn()} onEdit={vi.fn()} onReorder={vi.fn()} isLoading />
        );
        expect(screen.getByText('Reading progress')).toHaveAttribute('aria-busy', 'true');
        unmount();
        renderQueue({ tonight: null, loadError: 'boom', onRetry });
        expect(screen.getByRole('alert')).toHaveTextContent('Could not load progress.');
        await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
        expect(onRetry).toHaveBeenCalled();
    });
});

describe('ExecutionQueue checklist', () => {
    it('opens the checklist, ticks an item and returns focus to the button on close', async () => {
        const props = renderQueue();
        const opener = screen.getByRole('button', { name: 'Checklist (2)' });
        await userEvent.click(opener);
        const dialog = screen.getByRole('dialog', { name: 'Checklist for tonight' });
        const open = within(dialog).getByRole('checkbox', { name: /Take new flats/ });
        expect(open).not.toBeChecked();
        expect(within(dialog).getByRole('checkbox', { name: /Retake the old biases/ })).toBeChecked();
        await userEvent.click(open);
        expect(props.onTickChecklistItem).toHaveBeenCalledWith('c1');
        await userEvent.keyboard('{Escape}');
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        await waitFor(() => expect(opener).toHaveFocus());
    });

    it('closes with the Close button and returns focus', async () => {
        renderQueue();
        const opener = screen.getByRole('button', { name: /Checklist/ });
        await userEvent.click(opener);
        await userEvent.click(screen.getByRole('button', { name: 'Close' }));
        await waitFor(() => expect(opener).toHaveFocus());
    });

    it('shows the empty state when the checklist has no items', async () => {
        renderQueue({ tonight: { ...tonight, checklist: [] } });
        await userEvent.click(screen.getByRole('button', { name: 'Checklist (0)' }));
        expect(screen.getByText(/Nothing on the checklist/)).toBeInTheDocument();
    });

    it('explains that nothing is planned yet', async () => {
        renderQueue({ tonight: null });
        await userEvent.click(screen.getByRole('button', { name: 'Checklist (0)' }));
        expect(screen.getByText(/Nothing is planned for tonight yet. Add/)).toBeInTheDocument();
    });

    it('shows a refused tick as an alert', async () => {
        renderQueue({ tickError: 'Your tick was not saved: conflict' });
        await userEvent.click(screen.getByRole('button', { name: /Checklist/ }));
        expect(screen.getByRole('alert')).toHaveTextContent('Your tick was not saved');
    });
});

describe('ExecutionQueue monitor mode and keyboard', () => {
    it('starts the session when the app may command the equipment', async () => {
        availability.canCommand = true;
        vi.mocked(beginImagingSession).mockResolvedValue(undefined as never);
        renderQueue();
        await userEvent.click(screen.getByRole('button', { name: 'Start Imaging Session' }));
        expect(beginImagingSession).toHaveBeenCalled();
    });

    it('greys Start while Ekos controls the equipment and gives a Why unavailable button', async () => {
        availability.canCommand = false;
        availability.reason = 'Equipment commands are off. Ekos controls the equipment.';
        vi.mocked(beginImagingSession).mockClear();
        renderQueue();
        const start = screen.getByRole('button', { name: 'Start Imaging Session' });
        expect(start).toBeDisabled();
        expect(start).toHaveAttribute('aria-disabled', 'true');
        await userEvent.click(start);
        expect(beginImagingSession).not.toHaveBeenCalled();
        await userEvent.click(screen.getByRole('button', { name: 'Why unavailable?' }));
        expect(screen.getByRole('note')).toHaveTextContent('Ekos controls the equipment');
        availability.canCommand = true;
    });

    it('shows a refused start as visible alert text', async () => {
        availability.canCommand = true;
        vi.mocked(beginImagingSession).mockRejectedValue(new Error('Ekos is busy'));
        renderQueue();
        await userEvent.click(screen.getByRole('button', { name: 'Start Imaging Session' }));
        expect(await screen.findByRole('alert')).toHaveTextContent('Could not start the imaging session: Ekos is busy');
    });

    it('moves an observation later and earlier with buttons', async () => {
        const props = renderQueue();
        await userEvent.click(screen.getByRole('button', { name: 'Move M 81 later' }));
        expect(props.onReorder).toHaveBeenLastCalledWith(['e2', 'e1', 'e3', 'e4']);
        expect(screen.queryByRole('button', { name: 'Move M 51 later' })).not.toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Move M 81 earlier' }));
        expect(props.onReorder).toHaveBeenLastCalledWith(['e1', 'e2', 'e3', 'e4']);
    });

    it('shows only the minimal items on a card', () => {
        renderQueue();
        const card = screen.getByText('M 81').closest('.imaging-card') as HTMLElement;
        expect(within(card).getByText('20 min')).toBeInTheDocument();
        expect(within(card).getByText('Imaging now')).toBeInTheDocument();
        expect(within(card).getByText('12 of 20 frames')).toBeInTheDocument();
        expect(within(card).getByRole('button', { name: 'Move M 81 later' })).toBeInTheDocument();
        expect(card.querySelector('table, .mini-table, .card-body')).toBeNull();
        expect(screen.queryByText(/Timing point/)).not.toBeInTheDocument();
        expect(screen.queryByText(/TTL/)).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /show details|hide details/ })).not.toBeInTheDocument();
    });

    it('formats the total time in minutes and hours', () => {
        expect(formatTotalTime(180)).toBe('3 min');
        expect(formatTotalTime(3600)).toBe('1 h');
        expect(formatTotalTime(4800)).toBe('1 h 20 min');
    });

    it('shows an observation in the editor from the pencil or a click on the card', async () => {
        const props = renderQueue();
        await userEvent.click(screen.getByRole('button', { name: 'Edit M 13' }));
        expect(props.onEdit).toHaveBeenLastCalledWith(observations[1]);
        await userEvent.click(screen.getByText('M 81'));
        expect(props.onEdit).toHaveBeenLastCalledWith(observations[0]);
    });

    it('offers no Edit and no Remove on a card that has pictures', () => {
        renderQueue();
        expect(screen.queryByRole('button', { name: 'Edit M 81' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Remove M 57' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Remove M 13' })).toBeInTheDocument();
    });

    it('asks before it takes an observation out', async () => {
        const props = renderQueue();
        await userEvent.click(screen.getByRole('button', { name: 'Remove M 13' }));
        expect(props.onRemove).not.toHaveBeenCalled();
        await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove' }));
        expect(props.onRemove).toHaveBeenCalledWith('e2');
    });

    it('shows a refused change as an alert', () => {
        renderQueue({ changeError: "Tonight's package was not changed: conflict" });
        expect(screen.getByRole('alert')).toHaveTextContent('was not changed: conflict');
    });

    it('keeps Tab inside the checklist dialog', async () => {
        renderQueue();
        await userEvent.click(screen.getByRole('button', { name: /Checklist/ }));
        const dialog = screen.getByRole('dialog');
        const close = within(dialog).getByRole('button', { name: 'Close' });
        close.focus();
        await userEvent.tab();
        expect(dialog.contains(document.activeElement)).toBe(true);
        await userEvent.tab({ shift: true });
        await userEvent.tab({ shift: true });
        expect(dialog.contains(document.activeElement)).toBe(true);
    });
});
