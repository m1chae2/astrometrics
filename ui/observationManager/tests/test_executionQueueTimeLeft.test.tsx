/**
 * @file test_executionQueueTimeLeft.test.tsx
 * @description Tests of the time left in the Execution Queue: the rows on the card being taken, the
 * total on the other cards, a backend that sends no time left, the line about a target that sets
 * too soon, the title bar text, the guiding word, and reading the package again while a session runs.
 */
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, renderHook, screen, within, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ExecutionQueue } from '../ExecutionQueue';
import { useLiveGuiding } from '../hooks/useLiveGuiding';
import { SESSION_REFRESH_MS, useTonightPackage } from '../hooks/useTonightPackage';
import {
    FilterType, FrameType, ObjectVisibility, Observation, ObservationPackage, RemainingExposure,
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
    telescope: {} as { guidingRmsTotal?: number | null; guidingLevel?: string | null },
    session: null as Record<string, unknown> | null,
}));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ telescope: app.telescope, session: app.session, activeJobs: app.activeJobs, processing: [], connected: true, hasSystemState: true }),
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
});

/** Builds tonight's package. */
const packageOf = (...observations: Observation[]): ObservationPackage => ({
    id: 's1', night: '2026-12-24', revision: 1, observations, checklist: [],
} as unknown as ObservationPackage);

/** Renders the queue with the given package. */
function renderQueue(
    tonight: ObservationPackage | null, extra: Partial<React.ComponentProps<typeof ExecutionQueue>> = {}
) {
    return render(
        <ExecutionQueue
            tonight={tonight} readAt={READ_AT} onRemove={vi.fn()} onEdit={vi.fn()} onReorder={vi.fn()} {...extra}
        />
    );
}

/** The card of a target. */
const cardOf = (targetId: string) => screen.getByText(targetId).closest('.imaging-card') as HTMLElement;

/** A target that sets the given number of minutes after the read. */
const setsAfter = (id: string, minutes: number): ObjectVisibility =>
    ({ id, set_utc: new Date(READ_AT + minutes * 60_000).toISOString().slice(11, 19) }) as ObjectVisibility;

describe('Execution Queue time left', () => {
    beforeEach(() => { app.activeJobs = []; app.session = null; });

    it('lists two rows of one filter and the total on the card being taken', () => {
        renderQueue(packageOf(observation('M 81', 'running', [row(30, 4, 10, 180), row(60, 0, 5, 4920)])));
        const card = cardOf('M 81');
        expect(within(card).getByText('1 h 25 min left')).toBeInTheDocument();
        expect(within(card).getByText('L 30 s: 4 of 10 · 3 min left')).toBeInTheDocument();
        expect(within(card).getByText('L 60 s: 0 of 5 · 1 h 22 min left')).toBeInTheDocument();
        expect(within(card).queryByRole('progressbar')).not.toBeInTheDocument();
    });

    it('leaves out finished rows and writes a short time as under 1 min', () => {
        renderQueue(packageOf(observation('M 81', 'running', [row(30, 10, 10, 0), row(10, 4, 5, 20)])));
        const card = cardOf('M 81');
        expect(within(card).getAllByRole('listitem')).toHaveLength(1);
        expect(within(card).getByText('L 10 s: 4 of 5 · under 1 min left')).toBeInTheDocument();
        expect(within(card).getByText('under 1 min left')).toBeInTheDocument();
    });

    it('shows three rows and counts the rest when more than four are unfinished', () => {
        const rows = [10, 20, 30, 40, 50].map((exposureS) => row(exposureS, 0, 1, 60));
        renderQueue(packageOf(observation('M 81', 'running', rows)));
        const items = within(cardOf('M 81')).getAllByRole('listitem').map((item) => item.textContent);
        expect(items).toHaveLength(4);
        expect(items[3]).toBe('2 more');
    });

    it('keeps another card small and counts pictures not downloaded yet', () => {
        renderQueue(packageOf(observation('M 13', 'planned', [row(60, 2, 5, 2400)])));
        const card = cardOf('M 13');
        expect(within(card).getByText('40 min left')).toBeInTheDocument();
        expect(within(card).getByText('2 of 5 frames')).toBeInTheDocument();
        expect(within(card).queryByRole('list')).not.toBeInTheDocument();
    });

    it('looks as before when the backend sends no time left', () => {
        renderQueue(packageOf(observation('M 81', 'running')), { guidingNow: { errorArcsec: 0.6, level: 'good' } });
        const card = cardOf('M 81');
        expect(within(card).getByText('5 min')).toBeInTheDocument();
        expect(within(card).getByText('0 of 5 frames')).toBeInTheDocument();
        expect(within(card).queryByRole('list')).not.toBeInTheDocument();
        expect(screen.queryByText(/Guiding/)).not.toBeInTheDocument();
        expect(screen.getByText(/^as of/)).toBeInTheDocument();
    });

    it('says how long before it is done the target sets', () => {
        renderQueue(packageOf(observation('M 81', 'running', [row(60, 0, 60, 3600)])), {
            visibleTargets: [setsAfter('m81', 20)],
        });
        expect(screen.getByText('Sets 40 min before it is done')).toBeInTheDocument();
    });

    /** A target that leaves the altitude limits the given number of minutes after the read. */
    const leavesAfter = (minutes: number, extra: Partial<ObjectVisibility> = {}): ObjectVisibility => ({
        id: 'M 81', transit_utc: '00:00:00', observable_from: null,
        observable_until: new Date(READ_AT + minutes * 60_000).toISOString(), ...extra,
    }) as ObjectVisibility;

    it('says a target still rising gets too high, and one past transit too low', () => {
        const limits = { min: 30, max: 80 };
        const oneHour = packageOf(observation('M 81', 'running', [row(60, 0, 60, 3600)]));
        const transitAfter = (minutes: number) =>
            new Date(READ_AT + minutes * 60_000).toISOString().slice(11, 19);
        const { unmount } = renderQueue(oneHour, {
            visibleTargets: [leavesAfter(20, { transit_utc: transitAfter(60) })], altitudeLimits: limits,
        });
        expect(screen.getByText('Too high 40 min before it is done')).toBeInTheDocument();
        unmount();
        renderQueue(oneHour, {
            visibleTargets: [leavesAfter(20, { transit_utc: transitAfter(-60) })], altitudeLimits: limits,
        });
        expect(screen.getByText('Too low 40 min before it is done')).toBeInTheDocument();
    });

    it.each([
        ['it never leaves the limits', { observable_until: null }],
        ['it is not within the limits yet', { observable_from: new Date(READ_AT + 60_000).toISOString() }],
    ])('says nothing about the limits when %s', (_, extra) => {
        renderQueue(packageOf(observation('M 81', 'running', [row(60, 0, 60, 3600)])), {
            visibleTargets: [leavesAfter(20, extra)],
        });
        expect(screen.queryByText(/before it is done/)).not.toBeInTheDocument();
    });

    it.each([
        ['there is time enough', [setsAfter('M 81', 90)]],
        ['it is up all night', [{ id: 'M 81', set_utc: 'Circumpolar' } as ObjectVisibility]],
        ['it is not in the list', []],
    ])('says nothing about setting when %s', (_, visibleTargets) => {
        renderQueue(packageOf(observation('M 81', 'running', [row(60, 0, 60, 3600)])), { visibleTargets });
        expect(screen.queryByText(/before it is done/)).not.toBeInTheDocument();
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

    it.each([[0.6, 'good', 'Guiding 0.60″'], [1.234, 'high', 'Guiding 1.23″']] as const)(
        'shows an error of %s on the card being taken only (judged: %s)', (errorArcsec, level, label) => {
            renderQueue(packageOf(
                observation('M 81', 'running', [row(60, 0, 5, 300)]),
                observation('M 13', 'planned', [row(60, 0, 5, 300)]),
            ), { guidingNow: { errorArcsec, level } });
            expect(within(cardOf('M 81')).getByText(label)).toBeInTheDocument();
            expect(within(cardOf('M 13')).queryByText(label)).not.toBeInTheDocument();
        }
    );

    it('shows no guiding when nothing guides', () => {
        renderQueue(packageOf(observation('M 81', 'running', [row(60, 0, 5, 300)])), { guidingNow: null });
        expect(screen.queryByText(/Guiding/)).not.toBeInTheDocument();
    });
});

describe('guiding now', () => {
    it('gives the backend total and judgment, only while an observation is being taken', () => {
        app.telescope = { guidingRmsTotal: 2.4, guidingLevel: 'high' };
        expect(renderHook(() => useLiveGuiding(false)).result.current).toBeNull();
        expect(renderHook(() => useLiveGuiding(true)).result.current).toEqual({ errorArcsec: 2.4, level: 'high' });
        app.telescope = { guidingRmsTotal: null };
        expect(renderHook(() => useLiveGuiding(true)).result.current).toBeNull();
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
