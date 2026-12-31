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
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { callBackend } from '../../common/services/backendApi';
import { ExecutionQueue } from '../ExecutionQueue';
import { DarksCard, ImagingCard } from '../ImagingCard';
import { formatTotalTime } from '../ImagingCard';
import { beginImagingSession } from '../../common/services/sequencerService';
import { emitToast } from '../../common/utils/emitToast';
import { FilterType, FrameType, Observation, ObservationChip, ObservationSchedule } from '../../common/types/backendTypes';

vi.mock('../../common/utils/emitToast', () => ({ emitToast: vi.fn() }));

vi.mock('../../common/services/backendApi', async (importOriginal) => ({
    ...(await importOriginal<typeof import('../../common/services/backendApi')>()),
    callBackend: vi.fn(),
}));

vi.mock('../../common/services/sequencerService', () => ({ beginImagingSession: vi.fn() }));

/** What the mocked app state answers for the session; tests change it. */
const app = vi.hoisted(() => ({ canStart: true }));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({
        activeJobs: [], processing: [], connected: true, hasSystemState: true,
        session: {
            state: 'idle', controls_locked: false,
            can: { start: app.canStart, pause: false, skip: false, stop: false, park: true },
        },
    }),
}));

/** The chips the backend gives, by an observation's status. */
const CHIPS: Record<string, ObservationChip> = {
    running: { code: 'running', label: 'Running', tone: 'info' },
    complete: { code: 'complete', label: 'Done', tone: 'ok' },
    incomplete: { code: 'incomplete', label: 'Incomplete', tone: 'warning' },
};

/** Builds an observation of tonight with some of its pictures captured. */
const observation = (id: string, targetId: string, requested: number, captured: number, status: string): Observation => ({
    id, target_id: targetId, status, chip: CHIPS[status] ?? null, is_plan_fixed: captured > 0 || status === 'running', night: '2026-10-25',
    light_frames: requested, light_frames_taken: captured,
    plan: {
        exposures: [{ frame_type: FrameType.LIGHT, filter: FilterType.L, count: requested, exposure_s: 60 }],
        exposure_s: requested * 60,
    },
    captured: captured === 0 ? null : {
        frame_count: captured, frames_excluded: 0, exposure_s: captured * 60, planned_fraction: captured / requested,
        started_at: '2026-10-25T21:00:00Z', ended_at: '2026-10-25T22:00:00Z',
    },
});

const observations = [
    observation('e1', 'M 81', 20, 12, 'running'),
    observation('e2', 'M 13', 10, 0, 'planned'),
    observation('e3', 'M 57', 5, 5, 'complete'),
    observation('e4', 'M 51', 5, 0, 'incomplete'),
];

const tonight: ObservationSchedule = {
    id: 's1', night: '2026-10-25', configuration_id: 'c', status: 'running', revision: 3, observations,
    checklist: [
        { item_id: 'c1', rule: 'flat_residual', label: 'Take new flats', created_at: '2026-10-25T01:00:00Z' },
        { item_id: 'c2', rule: 'bias_old', label: 'Retake the old biases', created_at: '2026-10-25T01:00:00Z', ticked_at: '2026-10-25T02:00:00Z' },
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

    it('shows a status word on every other card', () => {
        renderQueue();
        expect(within(screen.getByText('M 13').closest('.imaging-card') as HTMLElement).queryByText('Planned')).not.toBeInTheDocument();
        // A finished target has no card.
        expect(screen.queryByText('M 57')).not.toBeInTheDocument();
        expect(within(screen.getByText('M 51').closest('.imaging-card') as HTMLElement).getByText('Incomplete')).toBeInTheDocument();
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
        const empty = observation('e6', 'M 33', 0, 0, 'planned');
        renderQueue({ tonight: { ...tonight, observations: [{
            ...empty, plan: { exposures: [] }, chip: { code: 'no_exposures', label: 'No exposures', tone: 'warning' },
        }] } });
        expect(screen.getAllByText('No exposures')).toHaveLength(1);
        expect(screen.queryByText('1 min')).not.toBeInTheDocument();
    });

    it('shows the same target twice, each card with its own frames', () => {
        const stopped = observation('e3', 'M 57', 5, 3, 'incomplete');
        renderQueue({ tonight: { ...tonight, observations: [stopped, observation('e5', 'M 57', 20, 12, 'planned')] } });
        expect(screen.getAllByText('M 57')).toHaveLength(2);
        expect(screen.getByText('3 of 5')).toBeInTheDocument();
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
        // The finished M 57 has no card, so the third card is M 51.
        const carried = dataTransfer();
        fireEvent.pointerDown(third.querySelector('.queue-card__name')!);
        fireEvent.dragStart(third, { dataTransfer: carried });
        fireEvent.dragEnter(first, { dataTransfer: carried });
        // The new order shows before it is saved.
        expect(shownOrder()).toEqual(['M 51', 'M 81', 'M 13']);
        expect(props.onReorder).not.toHaveBeenCalled();
        const [landed] = screen.getAllByRole('group');
        fireEvent.drop(landed, { dataTransfer: carried });
        fireEvent.dragEnd(landed, { dataTransfer: carried });
        expect(vi.mocked(props.onReorder).mock.calls).toEqual([[['e4', 'e1', 'e2', 'e3']]]);
    });

    it('takes the order back when a drag is given up, and saves nothing', () => {
        const props = renderQueue();
        const [first, second] = screen.getAllByRole('group');
        const carried = dataTransfer();
        fireEvent.pointerDown(second.querySelector('.queue-card__name')!);
        fireEvent.dragStart(second, { dataTransfer: carried });
        fireEvent.dragEnter(first, { dataTransfer: carried });
        fireEvent.dragEnd(screen.getAllByRole('group')[0], { dataTransfer: carried });
        expect(shownOrder()).toEqual(['M 81', 'M 13', 'M 51']);
        expect(props.onReorder).not.toHaveBeenCalled();
    });

    it('moves a card with Alt and an arrow, keeps focus on it and says its place', () => {
        const props = renderQueue();
        const card = screen.getByRole('group', { name: 'M 81' });
        card.focus();
        fireEvent.keyDown(card, { key: 'ArrowRight', altKey: true });
        expect(props.onReorder).toHaveBeenLastCalledWith(['e2', 'e1', 'e3', 'e4']);
        expect(screen.getByRole('group', { name: 'M 81' })).toHaveFocus();
        expect(screen.getByText('M 81 is now 2 of 3')).toBeInTheDocument();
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
        expect(screen.queryByRole('button', { name: 'Remove M 81' })).not.toBeInTheDocument();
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
        ['left out', { status: 'incomplete', chip: { code: 'skipped', label: 'Skipped', tone: 'neutral' } }, 'Running step', 'Skipped'],
        ['running', { status: 'running', chip: CHIPS.running }, 'Aligning', 'Aligning'],
        ['warned', { status: 'planned', chip: { code: 'sets', label: 'Sets at', tone: 'warning', at_utc: '2026-10-25T21:20:00Z' } }, null, /^Sets at /],
    ])('shows one chip in the top bar (%s)', (_, fields, step, word) => {
        const item = { ...observations[1], ...fields } as Observation;
        const live = step ? { controls_locked: true, state: 'running', step_label: step } : null;
        render(<ImagingCard observation={item} onRemove={vi.fn()} onEdit={vi.fn()} live={live as never} />);
        const bar = document.querySelector('.queue-card__bar') as HTMLElement;
        expect(bar.querySelectorAll('.status-chip')).toHaveLength(1);
        expect(within(bar).getByText(word)).toBeInTheDocument();
    });

    it('shows one Darks card after the targets, not draggable, with only a Remove button', async () => {
        const onRemoveDarks = vi.fn();
        const night_darks = [{ exposure_s: 300, count: 20, frames_taken: 0 }];
        renderQueue({ tonight: { ...tonight, night_darks }, onRemoveDarks });
        const card = screen.getByRole('group', { name: 'Calibration' });
        expect(card).toHaveTextContent('After the targets');
        expect(card).toHaveTextContent('20 × 300 s');
        expect(card).not.toHaveAttribute('draggable');
        expect(within(card).getByRole('progressbar')).toHaveAttribute('aria-valuetext', '0 of 20');
        expect(within(card).getAllByRole('button')).toHaveLength(1);
        await userEvent.click(within(card).getByRole('button', { name: 'Remove Calibration' }));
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
            const card = screen.getByRole('group', { name: 'Calibration' });
            expect(within(card).getByText(chip)).toBeInTheDocument();
            expect(within(card).getByText(line)).toBeInTheDocument();
        }
    );

    it('shows the chip it is given, and leaves dark rows off a target card', () => {
        const rows = [
            { frame_type: FrameType.LIGHT, filter: FilterType.L, count: 5, exposure_s: 300 },
            { frame_type: FrameType.DARK, count: 20, exposure_s: 300 },
        ];
        const item = {
            ...observations[1], plan: { exposures: rows }, light_frames: 5,
            chip: { code: 'calibration_missing', label: 'No darks/flats', tone: 'warning' },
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
        plan: { exposures: [{ frame_type: 'Light', filter: 'L', count: 10, exposure_s: 60 }] },
    }) as unknown as Observation;

    it.each([
        [{ good: 12, clouded: 3 }, '3 clouded'],
        [{ out_of_focus: 1 }, '1 out of focus'],
        [{ clouded: 2, trailed: 1 }, '2 clouded, 1 stretched'],
        [{ clouded: 3, drifting: 2 }, '3 clouded, 2 drifting'],
    ])('writes %o as "%s"', (verdicts, text) => {
        render(<ImagingCard observation={observation(verdicts)} onRemove={vi.fn()} onEdit={vi.fn()} />);
        expect(screen.getByRole('button', { name: text })).toHaveClass('queue-card__problems');
    });

    /** The count opens the pictures, the ones with a problem at the top, without picking the card. */
    it('opens the pictures with the problems first', async () => {
        const taken = { started_at: '2026-10-25T20:00:00', ended_at: '2026-10-25T21:00:00', frame_count: 2 };
        vi.mocked(callBackend).mockImplementation(async (method) => (method === 'target:get_files'
            ? { files: [
                { path: '/a.fits', name: 'good.fits', date: '2026-10-25 20:50:00', filter: 'L' },
                { path: '/b.fits', name: 'cloud.fits', date: '2026-10-25 20:10:00', filter: 'L' },
            ] }
            : { stacked_at: null, live_verdicts: { '/b.fits': 'clouded' }, frames: [
                { path: '/a.fits', name: 'good.fits', state: 'not_stacked' },
                { path: '/b.fits', name: 'cloud.fits', state: 'not_stacked' },
            ] }) as never);
        const onEdit = vi.fn();
        render(
            <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
                <ImagingCard
                    observation={{ ...observation({ clouded: 1 }), captured: taken } as unknown as Observation}
                    onRemove={vi.fn()} onEdit={onEdit}
                />
            </QueryClientProvider>,
        );
        fireEvent.click(screen.getByRole('button', { name: '1 clouded' }));
        const table = await screen.findByRole('group', { name: 'Pictures of M 81' });
        await waitFor(() => expect(within(table).getByText('Clouded')).toBeInTheDocument());
        const names = within(table).getAllByRole('row').slice(1).map((row) => row.querySelector('td')?.textContent);
        expect(names).toEqual(['cloud.fits', 'good.fits']);
        expect(within(table).getByText('Not stacked yet')).toBeInTheDocument();
        expect(onEdit).not.toHaveBeenCalled();
    });

    it.each<[Record<string, number> | undefined]>([[undefined], [{}], [{ good: 12 }]])('writes nothing on a good night (%o)', (verdicts) => {
        const { container } = render(<ImagingCard observation={observation(verdicts)} onRemove={vi.fn()} onEdit={vi.fn()} />);
        expect(container.querySelector('.queue-card__problems')).toBeNull();
    });
});

describe('ImagingCard note', () => {
    const long = 'A long note about why this target is worth the night, far too long for one card. '.repeat(3).trim();
    /** An observation of tonight with some exposure rows and a note. */
    const noted = (rows: number, notes: string): Observation => ({
        ...observation('n1', 'M 13', 10, 0, 'planned'),
        notes,
        plan: {
            exposures: Array.from({ length: rows }, (_, index) => (
                { frame_type: FrameType.LIGHT, filter: FilterType.L, count: 10, exposure_s: 60 + index }
            )),
        },
    });

    it('writes the first line of the note where a row place is free', () => {
        for (const rows of [1, 2]) {
            const { container, unmount } = render(
                <ImagingCard observation={noted(rows, `${long}\nA second line`)} onRemove={vi.fn()} onEdit={vi.fn()} />
            );
            expect(container.querySelector('.queue-card__note')?.textContent).toBe(long);
            unmount();
        }
    });

    it('shows no note on a full card, when the note is empty, or for the app\'s reason alone', () => {
        const suggested: Observation = { ...noted(1, ''), suggestion: { reason: 'It has 25 min now.', confidence: 'estimate' } };
        for (const item of [noted(3, long), noted(1, ''), noted(1, '   '), suggested]) {
            const { container, unmount } = render(<ImagingCard observation={item} onRemove={vi.fn()} onEdit={vi.fn()} />);
            expect(container.querySelector('.queue-card__note')).toBeNull();
            expect(container.querySelector('.queue-card__rows--noted')).toBeNull();
            unmount();
        }
    });
});

describe('ImagingCard label of what the app made', () => {
    const byApp = { reason: 'It has 25 min now.', confidence: 'estimate' as const };
    /** The words of the chips of one card. */
    const chips = (item: Observation) => {
        const { container, unmount } = render(<ImagingCard observation={item} onRemove={vi.fn()} onEdit={vi.fn()} />);
        const words = Array.from(container.querySelectorAll('.status-chip')).map((chip) => chip.textContent);
        unmount();
        return words;
    };

    it('says Suggested where the top bar is free, and never for the user\'s own', () => {
        const item = observation('s1', 'M 13', 10, 0, 'planned');
        expect(chips({ ...item, suggestion: byApp })).toEqual(['Suggested']);
        expect(chips(item)).toEqual([]);
    });

    it('keeps the other chip, for which the bar has its one place', () => {
        const item: Observation = {
            ...observation('s2', 'M 13', 10, 0, 'planned'), suggestion: byApp,
            chip: { code: 'calibration_missing', label: 'No 600 s darks', tone: 'warning' },
        };
        expect(chips(item)).toEqual(['No 600 s darks']);
    });
});
