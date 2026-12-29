/**
 * @file test_executionQueueTimeLeft.test.tsx
 * @description Tests of the time left in the Execution Queue: the times and exposure lines on a card,
 * a backend that sends no time left, the warning about a target that sets too soon, the title bar text, and reading the package again while a session runs.
 */
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen, within, waitFor, renderHook } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ExecutionQueue } from '../ExecutionQueue';
import { SESSION_REFRESH_MS, useTonightPackage } from '../hooks/useTonightPackage';
import {
    FilterType, FrameType, Observation, ObservationSchedule, RemainingExposure,
  NightEvent,
} from '../../common/types/backendTypes';

const callBackendMock = vi.fn();
vi.mock('../../common/services/backendApi', async (importOriginal) => ({
    ...(await importOriginal<object>()),
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));
vi.mock('../../common/hooks/useCommandAvailability', () => ({
    useCommandAvailability: () => ({
        canCommand: true, reason: '', delegations: [], isChecking: false,
        canCommandCapability: () => true, reasonForCapability: () => '',
    }),
}));
/** What the mocked app state answers; tests change the running jobs. */
const app = vi.hoisted(() => ({
    activeJobs: [] as Record<string, unknown>[],
    session: null as Record<string, unknown> | null,
}));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ session: app.session, activeJobs: app.activeJobs, processing: [], connected: true, hasSystemState: true }),
}));

/** When the package was read: 10:00 PM, local time. */
const READ_AT = new Date(2026, 11, 24, 22, 0).getTime();

/** Builds one row of what is left. */
const row = (exposureS: number, taken: number, planned: number, timeS: number): RemainingExposure => ({
    filter: FilterType.L, exposure_s: exposureS, frames_taken: taken, frames_planned: planned, time_s: timeS,
});

/** Builds an observation from its remaining rows. Without rows, it has no `remaining` field. */
const observation = (
    id: string, status: string, rows?: RemainingExposure[], timeS?: number
): Observation => ({
    id, target_id: id, status,
    plan: {
        exposures: (rows ?? [row(60, 0, 5, 300)]).map((item) => ({
            frameType: FrameType.LIGHT, filter: item.filter, count: item.frames_planned, exposureS: item.exposure_s,
        })),
        exposure_s: 300,
    },
    ...(rows ? { remaining: { time_s: timeS ?? rows.reduce((total, item) => total + item.time_s, 0), exposures: rows } } : {}),
    light_frames: rows ? rows.reduce((total, item) => total + item.frames_planned, 0) : 5,
    light_frames_taken: (rows ?? []).reduce((total, item) => total + Math.min(item.frames_taken, item.frames_planned), 0),
    light_left_s: timeS ?? (rows ?? []).reduce((total, item) => total + item.time_s, 0),
});

/** Builds tonight's package. */
const packageOf = (...observations: Observation[]): ObservationSchedule => ({
    id: 's1', night: '2026-12-24', revision: 1, observations, checklist: [],
} as unknown as ObservationSchedule);

/** Renders the queue with the given package. */
function renderQueue(
    tonight: ObservationSchedule | null, extra: Partial<React.ComponentProps<typeof ExecutionQueue>> = {}
) {
    return render(
        <ExecutionQueue
            tonight={tonight} readAt={READ_AT} onRemove={vi.fn()} onEdit={vi.fn()} onReorder={vi.fn()} {...extra}
        />
    );
}

/** The card of a target. */
const cardOf = (targetId: string) => screen.getByText(targetId).closest('.imaging-card') as HTMLElement;

describe('Execution Queue time left', () => {
    beforeEach(() => { app.activeJobs = []; app.session = null; });

    it('shows the count and the total time left on the card being taken, and no rows', () => {
        renderQueue(packageOf(observation('M 81', 'running', [row(30, 4, 10, 180), row(60, 0, 5, 4920)])));
        const card = cardOf('M 81');
        expect(within(card).getByText('1 h 25 min left')).toBeInTheDocument();
        expect(within(card).getByText('4 of 15')).toBeInTheDocument();
    });

    it('writes a short time as under 1 min', () => {
        renderQueue(packageOf(observation('M 81', 'running', [row(30, 10, 10, 0), row(10, 4, 5, 20)])));
        expect(within(cardOf('M 81')).getByText('under 1 min left')).toBeInTheDocument();
    });

    it('counts pictures not downloaded yet', () => {
        renderQueue(packageOf(observation('M 13', 'planned', [row(60, 2, 5, 2400)])));
        const card = cardOf('M 13');
        expect(within(card).getByText('40 min left')).toBeInTheDocument();
        expect(within(card).getByText('2 of 5')).toBeInTheDocument();
    });


    it('writes when each target runs, as the backend says', () => {
        const from = new Date(2026, 11, 24, 21, 10).toISOString();
        const to = new Date(2026, 11, 24, 21, 36).toISOString();
        renderQueue(packageOf(
            { ...observation('M 81', 'running', [row(60, 0, 20, 1200)]), expected_start_utc: from, expected_end_utc: to },
            { ...observation('M 13', 'planned', [row(60, 0, 20, 1200)]), expected_start_utc: from, expected_end_utc: to },
        ));
        expect(within(cardOf('M 81')).getByText(/^9:10 – 9:36\sPM · 20 min left$/)).toBeInTheDocument();
        expect(within(cardOf('M 13')).getByText(/^9:10 – 9:36\sPM$/)).toBeInTheDocument();
    });

    it.each([['sets', /^Sets at 9:20\sPM$/], ['before_dark', 'Before dark'], ['after_dawn', 'After dawn']])(
        'warns when the pictures will not all be taken (%s)', (kind, text) => {
            const at = new Date(2026, 11, 24, 21, 20).toISOString();
            renderQueue(packageOf(
                { ...observation('M 81', 'planned', [row(60, 0, 60, 3600)]), problem_kind: kind, problem_at_utc: at },
            ));
            expect(within(cardOf('M 81')).getByText(text)).toBeInTheDocument();
        }
    );

    it.each([
        ['not_up', 'Not up yet'], ['late', /^Ends 9:20\sPM$/],
    ])('warns when a fixed time cannot be kept (%s)', (kind, text) => {
        const at = new Date(2026, 11, 24, 21, 20).toISOString();
        renderQueue(packageOf({
            ...observation('M 13', 'planned', [row(60, 0, 60, 3600)]),
            problem_kind: kind, problem_at_utc: at, problem_target: 'M 81',
        }));
        expect(within(cardOf('M 13')).getByText(text)).toBeInTheDocument();
    });

    /** Both cards say it, from the plan's timing: the one with the set start interrupts. */
    it('says which of two targets interrupts the other', () => {
        const early = new Date(2026, 11, 24, 21, 0).toISOString();
        const late = new Date(2026, 11, 24, 23, 0).toISOString();
        const one = (target: string, other: string, start: string, timing: string) => {
            const base = observation(target, 'planned', [row(60, 0, 60, 3600)]);
            return {
                ...base, plan: { ...base.plan, timing }, problem_kind: 'overlaps', problem_target: other, expected_start_utc: start,
            } as typeof base;
        };
        renderQueue(packageOf(one('M 81', 'M 1', early, 'SOONEST'), one('M 1', 'M 81', late, 'START_AT')));
        expect(within(cardOf('M 1')).getByText('Interrupts M 81')).toBeInTheDocument();
        const interrupted = within(cardOf('M 81')).getByText('Interrupted by M 1');
        expect(interrupted.closest('[data-status]')?.getAttribute('data-status')).toBe('error');
    });

    it('lets the later start interrupt when neither has a set start', () => {
        const early = new Date(2026, 11, 24, 21, 0).toISOString();
        const late = new Date(2026, 11, 24, 23, 0).toISOString();
        const one = (target: string, other: string, start: string) => ({
            ...observation(target, 'planned', [row(60, 0, 60, 3600)]),
            problem_kind: 'overlaps', problem_target: other, expected_start_utc: start,
        });
        renderQueue(packageOf(one('M 81', 'M 1', late), one('M 1', 'M 81', early)));
        expect(within(cardOf('M 81')).getByText('Interrupts M 1')).toBeInTheDocument();
        expect(within(cardOf('M 1')).getByText('Interrupted by M 81')).toBeInTheDocument();
    });

    it('draws the gap and the setup before their target from the night\'s events', () => {
        const at = (minute: number) => new Date(2026, 11, 24, 23, minute).toISOString();
        const night_events: NightEvent[] = [
            { kind: 'setup', state: 'done', start_utc: at(0), end_utc: at(5), duration_s: 300, observation_id: 'gone' },
            { kind: 'target', state: 'done', duration_s: 60, observation_id: 'gone' },
            { kind: 'gap', state: 'next', start_utc: at(5), end_utc: at(42), duration_s: 2220 },
            { kind: 'setup', state: 'running', duration_s: 300, observation_id: 'M 13', step: 'Aligning' },
            { kind: 'target', state: 'next', duration_s: 3600, observation_id: 'M 13' },
        ];
        const base = packageOf(observation('M 13', 'planned', [row(60, 0, 60, 3600)]));
        renderQueue({ ...base, night_events: night_events.map((event) => (
            event.observation_id === 'M 13' ? { ...event, observation_id: base.observations![0].id } : event
        )) });
        const gap = screen.getByRole('group', { name: 'Gap of 37 min' });
        expect(gap).not.toHaveAttribute('draggable');
        const setup = screen.getByRole('group', { name: 'Slew, Align, Guide for M 13, Aligning, 5 min' });
        expect(setup).toHaveTextContent('Aligning');
        expect(setup).not.toHaveAttribute('tabindex');
        expect(screen.getAllByRole('group', { name: /^Slew, Align, Guide/ })).toHaveLength(1);
    });

    it('marks the meridian flip beside the times of a target still to take', () => {
        const at = new Date(2026, 11, 24, 23, 42).toISOString();
        const night_events = ['M 81', 'M 13'].map((id) => ({
            kind: 'target' as const, state: 'next' as const, duration_s: 60, observation_id: id, meridian_flip_utc: at,
        }));
        renderQueue({ ...packageOf(observation('M 81', 'complete'), observation('M 13', 'planned')), night_events });
        expect(within(cardOf('M 13')).getByText(/^Flip 11:42\sPM$/)).toBeInTheDocument();
        expect(within(cardOf('M 81')).queryByText(/Flip/)).not.toBeInTheDocument();
    });

    it('shows the darkness left as a card, alone in an empty queue', () => {
        const night_events = [{
            kind: 'dark' as const, state: 'next' as const, duration_s: 27900,
            start_utc: new Date(2026, 11, 24, 22, 27).toISOString(), end_utc: new Date(2026, 11, 25, 6, 15).toISOString(),
        }];
        renderQueue({ ...packageOf(), night_events });
        const card = screen.getByRole('group', { name: '7 h 45 min of darkness left' });
        expect(card).toHaveTextContent(/10:27.+6:15\sAM/);
        expect(card).toHaveClass('queue-gap--dark');
        expect(screen.queryByText('Nothing planned for tonight')).not.toBeInTheDocument();
    });

    it('marks the card under way, dims a finished one and keeps the selection', () => {
        renderQueue(
            packageOf(
                observation('M 81', 'complete', [row(60, 0, 5, 300)]),
                observation('M 13', 'running', [row(60, 0, 60, 3600)]),
            ),
            { selectedId: 'M 13' }
        );
        expect(cardOf('M 81')).toHaveClass('queue-card--past');
        expect(cardOf('M 81')).toHaveTextContent('✓ M 81');
        expect(cardOf('M 13')).toHaveClass('queue-event--running');
        expect(cardOf('M 13')).toHaveAttribute('aria-current', 'step');
    });

    it('shows sunset and full darkness at one edge and the morning at the other', () => {
        const at = (hour: number) => new Date(2026, 11, 24, hour, 0).toISOString();
        renderQueue({
            ...packageOf(observation('M 81', 'planned', [row(60, 0, 5, 300)])),
            sunset_utc: at(17), dark_starts_utc: at(19), dark_ends_utc: at(29), sunrise_utc: at(31),
        });
        const names = [...document.querySelectorAll('.night-panel li')].map((item) => item.getAttribute('aria-label'));
        expect(names.map((name) => name?.replace(/\s?[AP]M$/, ''))).toEqual(
            ['Sunset 5:00', 'Dark 7:00', 'Dark ends 5:00', 'Sunrise 7:00']
        );
    });

    it.each([
        [1, 1, null],
        [2, 2, null],
        [4, 4, null],
        [8, 6, '+3 more'],
    ])('writes every exposure line of %i, or five lines and the count of the rest', (count, shown, more) => {
        renderQueue(packageOf(observation('M 81', 'planned', Array.from({ length: count }, (_, i) => row(10 + i, 0, 5, 300)))));
        const card = cardOf('M 81');
        expect(within(card).getAllByRole('listitem')).toHaveLength(shown);
        if (more) expect(within(card).getByRole('button', { name: more })).toBeInTheDocument();
        else expect(within(card).queryByRole('button', { name: /more$/ })).not.toBeInTheDocument();
    });

    it('shows the progress at zero, and no chip, before a session on a planned card', () => {
        renderQueue(packageOf(observation('M 81', 'planned', [row(60, 0, 5, 300)])));
        const card = cardOf('M 81');
        expect(within(card).getByRole('progressbar')).toHaveAttribute('aria-valuetext', '0 of 5');
        expect(within(card).queryByText('Planned')).not.toBeInTheDocument();
    });

    /** The backend adds up tonight; the queue only writes its numbers. */
    const can = { start: false, pause: false, skip: false, stop: false, park: false };

    it('says when a running session will be done, from the session', () => {
        const nightEndsAt = new Date(2026, 11, 25, 2, 40).toISOString();
        app.session = { can, state: 'running', nightLeftS: 16800, nightEndsAt };
        renderQueue(packageOf(
            observation('M 81', 'running', [row(60, 0, 60, 3600)]),
            observation('M 13', 'planned', [row(60, 0, 60, 13200)]),
            observation('M 57', 'complete', [row(60, 5, 5, 0)], 0),
        ));
        expect(screen.getByText(/^Done about 2:40\sAM$/)).toBeInTheDocument();
        expect(screen.queryByText(/as of/)).not.toBeInTheDocument();
    });

    it('says how much is planned when no session runs', () => {
        app.session = { can, state: 'idle', nightLeftS: 22200, nightEndsAt: null };
        renderQueue(packageOf(
            observation('M 81', 'planned', [row(60, 0, 60, 3600)]),
            observation('M 13', 'planned', [row(60, 0, 60, 18600)]),
        ));
        expect(screen.getByText('6 h 10 min planned')).toBeInTheDocument();
    });

    it('says nothing about time when tonight is empty', () => {
        renderQueue(packageOf());
        expect(screen.queryByText(/planned$|Done about|as of/)).not.toBeInTheDocument();
    });

});


describe('reading tonight again while a session runs', () => {
    afterEach(() => { vi.useRealTimers(); app.activeJobs = []; });

    it('reads again when the night is done', async () => {
        vi.useFakeTimers();
        callBackendMock.mockReset();
        callBackendMock.mockResolvedValue(packageOf());
        app.session = { state: 'running', controlsLocked: true };
        const client = new QueryClient();
        const { rerender } = renderHook(() => useTonightPackage(), {
            wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
        });
        await act(() => vi.advanceTimersByTimeAsync(10));
        app.session = { state: 'done', controlsLocked: false };
        rerender();
        await act(() => vi.advanceTimersByTimeAsync(10));
        expect(callBackendMock).toHaveBeenCalledTimes(2);
    });

    it('reads on each step of the run and at least every 15 seconds', async () => {
        vi.useFakeTimers();
        callBackendMock.mockReset();
        callBackendMock.mockResolvedValue(packageOf());
        app.activeJobs = [{ id: 'j1', jobType: 'observation_run', progressCurrent: 1, progressTotal: 10 }];
        const client = new QueryClient();
        const { rerender } = renderHook(() => useTonightPackage(), {
            wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
        });
        await act(() => vi.advanceTimersByTimeAsync(10));
        expect(callBackendMock).toHaveBeenCalledTimes(1);
        app.activeJobs = [{ id: 'j1', jobType: 'observation_run', progressCurrent: 2, progressTotal: 10 }];
        rerender();
        await act(() => vi.advanceTimersByTimeAsync(10));
        expect(callBackendMock).toHaveBeenCalledTimes(2);
        await act(() => vi.advanceTimersByTimeAsync(SESSION_REFRESH_MS));
        expect(callBackendMock).toHaveBeenCalledTimes(3);
    });
});

describe('A target the night left behind', () => {
    beforeEach(() => { app.activeJobs = []; app.session = null; });

    it.each([
        ['Alignment failure', 'Left out tonight: it could not be aligned.'],
        ['Skipped', 'Skipped by you after 1 of 5 pictures.'],
    ])('shows the chip %s in place of the status and the sentence', (label, reason) => {
        const left = { ...observation('M 81', 'incomplete', [row(60, 1, 5, 0)]), left_out_label: label, reason };
        renderQueue(packageOf(left));
        const card = cardOf('M 81');
        expect(within(card).getByText(label)).toBeInTheDocument();
        expect(within(card).queryByText('Incomplete')).not.toBeInTheDocument();
        expect(within(card).queryByText(reason)).not.toBeInTheDocument();
    });
});
