/**
 * @file test_executionQueueProgress.test.tsx
 * @description Tests of the Execution Queue strip's progress for tonight's package: the frame
 * progress bar, the "Running" chip and `aria-current="step"`, the status words, the "as of"
 * time, and the progress loading and error states.
 */
import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ExecutionQueue } from '../ExecutionQueue';
import { DarksCard, ImagingCard } from '../ImagingCard';
import { formatTotalTime } from '../ImagingCard';
import { isPlanFixed } from '../observationModel';
import { beginImagingSession } from '../../common/services/sequencerService';
import { emitToast } from '../../common/utils/emitToast';
import { FilterType, FrameType, Observation, ObservationSchedule } from '../../common/types/backendTypes';

vi.mock('../../common/utils/emitToast', () => ({ emitToast: vi.fn() }));

vi.mock('../../common/services/sequencerService', () => ({ beginImagingSession: vi.fn() }));

/** What the mocked app state answers for the session; tests change it. */
const app = vi.hoisted(() => ({ canStart: true }));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({
        activeJobs: [], processing: [], connected: true, hasSystemState: true,
        session: {
            state: 'idle', controlsLocked: false,
            can: { start: app.canStart, pause: false, skip: false, stop: false, park: true },
        },
    }),
}));

/** Builds an observation of tonight with some of its pictures captured. */
const observation = (id: string, targetId: string, requested: number, captured: number, status: string, reason = ''): Observation => ({
    id, target_id: targetId, status, reason, night: '2026-10-25',
    light_frames: requested, light_frames_taken: captured,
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

const tonight: ObservationSchedule = {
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
        ...overrides,
    };
    render(<ExecutionQueue {...props} />);
    return props;
}

describe('ExecutionQueue progress', () => {
    it('shows "12 of 20" and marks the observation being taken', () => {
        renderQueue();
        const bar = screen.getByRole('progressbar', { name: 'Frames captured for M 81' });
        expect(bar).toHaveAttribute('aria-valuetext', '12 of 20');
        expect(screen.getByText('12 of 20')).toBeInTheDocument();
        const imagingCard = screen.getByText('M 81').closest('.imaging-card') as HTMLElement;
        expect(imagingCard).toHaveAttribute('aria-current', 'step');
        expect(within(imagingCard).getByText('Running')).toBeInTheDocument();
        expect(screen.getAllByText('Running')).toHaveLength(1);
        const otherCard = screen.getByText('M 13').closest('.imaging-card') as HTMLElement;
        expect(otherCard).not.toHaveAttribute('aria-current');
    });

    it('shows a status word on every other card, and leaves the reason to the editor', () => {
        renderQueue();
        expect(within(screen.getByText('M 13').closest('.imaging-card') as HTMLElement).queryByText('Planned')).not.toBeInTheDocument();
        expect(within(screen.getByText('M 57').closest('.imaging-card') as HTMLElement).getByText('Done')).toBeInTheDocument();
        expect(within(screen.getByText('M 51').closest('.imaging-card') as HTMLElement).getByText('Incomplete')).toBeInTheDocument();
        expect(screen.queryByText(/Camera offline/)).not.toBeInTheDocument();
        expect(screen.queryByText('Every planned exposure was taken.')).not.toBeInTheDocument();
    });

    it('says that taken pictures still have to be downloaded, and locks the plan', () => {
        const waiting = observation('e5', 'M 82', 5, 0, 'planned', 'Waiting for download. The app took 5 pictures that are not in the library yet.');
        renderQueue({ tonight: { ...tonight, observations: [waiting] } });
        const card = screen.getByText('M 82').closest('.imaging-card') as HTMLElement;
        expect(within(card).getByText('Not downloaded')).toBeInTheDocument();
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
        renderQueue({ tonight: { ...tonight, observations: [{ ...observations[1], plan: { exposures: [] }, light_frames: 0 }] } });
        expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    });

    it('says No exposures, once, on a card with nothing to take', () => {
        const empty = observation('e6', 'M 33', 0, 0, 'planned', 'No exposures');
        renderQueue({ tonight: { ...tonight, observations: [{ ...empty, plan: { exposures: [] } }] } });
        expect(screen.getAllByText('No exposures')).toHaveLength(1);
        expect(screen.queryByText('1 min')).not.toBeInTheDocument();
    });

    it('shows the same target twice, each card with its own frames', () => {
        renderQueue({ tonight: { ...tonight, observations: [observations[2], observation('e5', 'M 57', 20, 12, 'planned')] } });
        expect(screen.getAllByText('M 57')).toHaveLength(2);
        expect(screen.getByText('5 of 5')).toBeInTheDocument();
        expect(screen.getByText('12 of 20')).toBeInTheDocument();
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

describe('ExecutionQueue start and keyboard', () => {
    it('starts the session when the backend allows it', async () => {
        vi.mocked(beginImagingSession).mockResolvedValue(undefined as never);
        renderQueue();
        await userEvent.click(screen.getByRole('button', { name: 'Start' }));
        expect(beginImagingSession).toHaveBeenCalled();
    });

    it('greys Start when the backend does not allow it', async () => {
        app.canStart = false;
        vi.mocked(beginImagingSession).mockClear();
        renderQueue();
        const start = screen.getByRole('button', { name: 'Start' });
        expect(start).toBeDisabled();
        await userEvent.click(start);
        expect(beginImagingSession).not.toHaveBeenCalled();
        app.canStart = true;
    });

    it('tells a refused start in the notifications', async () => {
        vi.mocked(beginImagingSession).mockRejectedValue(new Error('The telescope is busy'));
        renderQueue();
        await userEvent.click(screen.getByRole('button', { name: 'Start' }));
        await vi.waitFor(() => expect(emitToast).toHaveBeenCalledWith(
            'Could not start: The telescope is busy', 'error', 'sequencer'
        ));
    });

    /** The cards' names, in the order shown. */
    const shownOrder = () => screen.getAllByRole('group').map((card) => card.getAttribute('aria-label'));
    const dataTransfer = () => ({ effectAllowed: '', dropEffect: '' });

    it('saves every id in the new order, with one call, when a card is dropped', () => {
        const props = renderQueue();
        const [first, , third] = screen.getAllByRole('group');
        const carried = dataTransfer();
        fireEvent.pointerDown(third.querySelector('.queue-card__name')!);
        fireEvent.dragStart(third, { dataTransfer: carried });
        fireEvent.dragEnter(first, { dataTransfer: carried });
        // The new order shows before it is saved.
        expect(shownOrder()).toEqual(['M 57', 'M 81', 'M 13', 'M 51']);
        expect(props.onReorder).not.toHaveBeenCalled();
        const [landed] = screen.getAllByRole('group');
        fireEvent.drop(landed, { dataTransfer: carried });
        fireEvent.dragEnd(landed, { dataTransfer: carried });
        expect(vi.mocked(props.onReorder).mock.calls).toEqual([[['e3', 'e1', 'e2', 'e4']]]);
    });

    it('takes the order back when a drag is given up, and saves nothing', () => {
        const props = renderQueue();
        const [first, second] = screen.getAllByRole('group');
        const carried = dataTransfer();
        fireEvent.pointerDown(second.querySelector('.queue-card__name')!);
        fireEvent.dragStart(second, { dataTransfer: carried });
        fireEvent.dragEnter(first, { dataTransfer: carried });
        fireEvent.dragEnd(screen.getAllByRole('group')[0], { dataTransfer: carried });
        expect(shownOrder()).toEqual(['M 81', 'M 13', 'M 57', 'M 51']);
        expect(props.onReorder).not.toHaveBeenCalled();
    });

    it('moves a card with Alt and an arrow, keeps focus on it and says its place', () => {
        const props = renderQueue();
        const card = screen.getByRole('group', { name: 'M 81' });
        card.focus();
        fireEvent.keyDown(card, { key: 'ArrowRight', altKey: true });
        expect(props.onReorder).toHaveBeenLastCalledWith(['e2', 'e1', 'e3', 'e4']);
        expect(screen.getByRole('group', { name: 'M 81' })).toHaveFocus();
        expect(screen.getByText('M 81 is now 2 of 4')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Move/ })).not.toBeInTheDocument();
    });

    it('takes the plan\'s order again when the change is not saved', () => {
        const all = { tonight, onRemove: vi.fn(), onEdit: vi.fn(), onReorder: vi.fn() };
        const { rerender } = render(<ExecutionQueue {...all} />);
        fireEvent.keyDown(screen.getByRole('group', { name: 'M 81' }), { key: 'ArrowRight', altKey: true });
        expect(shownOrder()[0]).toBe('M 13');
        rerender(<ExecutionQueue {...all} orderResets={1} />);
        expect(shownOrder()[0]).toBe('M 81');
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('shows only the minimal items on a card', () => {
        renderQueue();
        const card = screen.getByText('M 81').closest('.imaging-card') as HTMLElement;
        expect(within(card).getByText('20 min')).toBeInTheDocument();
        expect(within(card).getByText('Running')).toBeInTheDocument();
        expect(within(card).getByText('12 of 20')).toBeInTheDocument();
        expect(card).toHaveAttribute('draggable', 'true');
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

    it('shows an observation in the editor from a click on the card', async () => {
        const props = renderQueue();
        await userEvent.click(screen.getByText('M 13'));
        expect(props.onEdit).toHaveBeenLastCalledWith(observations[1]);
        expect(screen.queryByRole('button', { name: /^Edit M / })).not.toBeInTheDocument();
        await userEvent.click(screen.getByText('M 81'));
        expect(props.onEdit).toHaveBeenLastCalledWith(observations[0]);
    });

    it('offers no Remove on a card that has pictures', () => {
        renderQueue();
        expect(screen.queryByRole('button', { name: 'Remove M 57' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Remove M 13' })).toBeInTheDocument();
    });

    it('loads a row of a card with a click or Enter, and shows which one is loaded', async () => {
        const onEditRow = vi.fn();
        const props = renderQueue({ onEditRow, editingRow: { id: 'e2', index: 0 } });
        const row = screen.getByRole('button', { name: /^Edit row 1 of M 13/ });
        expect(row).toHaveAttribute('aria-pressed', 'true');
        await userEvent.click(row);
        row.focus();
        await userEvent.keyboard('{Enter}');
        expect(onEditRow.mock.calls).toEqual([[observations[1], 0], [observations[1], 0]]);
        expect(props.onEdit).not.toHaveBeenCalled();
    });

    it('asks before it takes an observation out', async () => {
        const props = renderQueue();
        await userEvent.click(screen.getByRole('button', { name: 'Remove M 13' }));
        expect(props.onRemove).not.toHaveBeenCalled();
        await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove' }));
        expect(props.onRemove).toHaveBeenCalledWith('e2');
    });

    it('offers to try again where a removal was refused, and mutes the times while a change is saved', () => {
        renderQueue({ failedRemovals: new Set(['e2']), isSaving: true });
        expect(screen.getByRole('button', { name: 'Remove M 13' })).toHaveTextContent('Try again');
        expect(screen.getByRole('button', { name: 'Remove M 13' })).toBeEnabled();
        expect(document.querySelector('.queue-row')).toHaveClass('queue-row--stale');
    });
});

describe('queue cards', () => {
    /** One chip at a time, the most important first. */
    it.each([
        ['left out', { status: 'incomplete', left_out_label: 'Skipped', problem_kind: 'sets' }, 'Running step', 'Skipped'],
        ['running', { status: 'running', problem_kind: 'sets' }, 'Aligning', 'Aligning'],
        ['warned', { status: 'planned', problem_kind: 'sets' }, null, /^Sets at /],
    ])('shows one chip in the top bar (%s)', (_, fields, step, word) => {
        const item = { ...observations[1], ...fields, problem_at_utc: '2026-10-25T21:20:00Z' } as Observation;
        const live = step ? { controlsLocked: true, state: 'running', stepLabel: step } : null;
        render(<ImagingCard observation={item} onRemove={vi.fn()} onEdit={vi.fn()} live={live as never} />);
        const bar = document.querySelector('.queue-card__bar') as HTMLElement;
        expect(bar.querySelectorAll('.status-chip')).toHaveLength(1);
        expect(within(bar).getByText(word)).toBeInTheDocument();
    });

    it('shows one Darks card after the targets, not draggable, with only a Remove button', async () => {
        const onRemoveDarks = vi.fn();
        const night_darks = [{ exposure_s: 300, count: 20, frames_taken: 0 }];
        renderQueue({ tonight: { ...tonight, night_darks }, onRemoveDarks });
        const card = screen.getByRole('group', { name: 'Darks' });
        expect(card).toHaveTextContent('After the targets');
        expect(card).toHaveTextContent('20 × 300 s');
        expect(card).not.toHaveAttribute('draggable');
        expect(within(card).getByRole('progressbar')).toHaveAttribute('aria-valuetext', '0 of 20');
        expect(within(card).getAllByRole('button')).toHaveLength(1);
        await userEvent.click(within(card).getByRole('button', { name: 'Remove Darks' }));
        await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove' }));
        expect(onRemoveDarks).toHaveBeenCalled();
    });

    it('takes a card by its bar only, never by a button or the chip', () => {
        renderQueue();
        const card = screen.getByRole('group', { name: 'M 13' });
        const carried = { effectAllowed: '', dropEffect: '' };
        fireEvent.pointerDown(within(card).getByRole('button', { name: 'Remove M 13' }));
        expect(fireEvent.dragStart(card, { dataTransfer: carried })).toBe(false);
        fireEvent.pointerDown(card.querySelector('.queue-card__name')!);
        expect(fireEvent.dragStart(card, { dataTransfer: carried })).toBe(true);
    });

    it.each([['waiting', 'Paused', 'Cover the telescope, then press Resume'],
        ['taking', 'Taking pictures', 'After the targets']] as const)(
        'says what the session does with the darks (%s)', (state, chip, line) => {
            render(<DarksCard lines={['20 × 300 s']} taken={3} asked={20} state={state} onRemove={vi.fn()} />);
            const card = screen.getByRole('group', { name: 'Darks' });
            expect(within(card).getByText(chip)).toBeInTheDocument();
            expect(within(card).getByText(line)).toBeInTheDocument();
        }
    );

    it('names missing calibration after a problem, and leaves dark rows off a target card', () => {
        const rows = [
            { frameType: FrameType.LIGHT, filter: FilterType.L, count: 5, exposureS: 300 },
            { frameType: FrameType.DARK, count: 20, exposureS: 300 },
        ];
        const item = {
            ...observations[1], plan: { exposures: rows }, calibration_label: 'No darks or flats', light_frames: 5,
        } as Observation;
        render(<ImagingCard observation={item} onRemove={vi.fn()} onEdit={vi.fn()} />);
        expect(screen.getByText('No darks/flats')).toBeInTheDocument();
        expect(screen.getByText('5 × 300 s L')).toBeInTheDocument();
        expect(screen.queryByText(/20 × 300/)).not.toBeInTheDocument();
        expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuetext', '0 of 5');
    });
});

describe('ImagingCard count of pictures with a problem', () => {
    const observation = (verdicts?: Record<string, number>) => ({
        id: 'p1', target_id: 'M 81', status: 'running', frame_verdicts: verdicts,
        plan: { exposures: [{ frameType: 'Light', filter: 'L', count: 10, exposureS: 60 }] },
    }) as unknown as Observation;

    it.each([
        [{ good: 12, clouded: 3 }, '3 clouded'],
        [{ out_of_focus: 1 }, '1 out of focus'],
        [{ clouded: 3, drifting: 2 }, '5 with problems'],
    ])('writes %o as "%s"', (verdicts, text) => {
        render(<ImagingCard observation={observation(verdicts)} onRemove={vi.fn()} onEdit={vi.fn()} />);
        expect(screen.getByText(text)).toHaveClass('queue-card__problems');
    });

    it.each<[Record<string, number> | undefined]>([[undefined], [{}], [{ good: 12 }]])('writes nothing on a good night (%o)', (verdicts) => {
        const { container } = render(<ImagingCard observation={observation(verdicts)} onRemove={vi.fn()} onEdit={vi.fn()} />);
        expect(container.querySelector('.queue-card__problems')).toBeNull();
    });
});
