/**
 * @file test_executionQueueFinished.test.tsx
 * @description Tests of finished targets in the Execution Queue: they have no card and no waits, the
 * other cards stay, a new order still names every observation, and what the row shows when all are done.
 */
import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { ExecutionQueue } from '../ExecutionQueue';
import { FilterType, FrameType, Observation, ObservationSchedule } from '../../common/types/backendTypes';

/** The session the mocked app state answers; tests change it. */
const app = vi.hoisted(() => ({ session: null as Record<string, unknown> | null }));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({
        session: app.session, activeJobs: [], processing: [], connected: true, hasSystemState: true,
    }),
}));

/**
 * Builds an observation of tonight with a wait before it.
 * @param id Its id.
 * @param targetId Its target.
 * @param status Its status.
 * @param gapMinutes The wait before it.
 * @return The observation.
 */
const observation = (id: string, targetId: string, status = 'planned', gapMinutes = 5): Observation => ({
    id, target_id: targetId, status, night: '2026-10-25', gap_before_min: gapMinutes,
    chip: status === 'complete' ? { code: 'complete', label: 'Done', tone: 'ok' } : null,
    is_plan_fixed: status !== 'planned',
    light_frames: 10, light_frames_taken: status === 'complete' ? 10 : 0,
    plan: { exposures: [{ frame_type: FrameType.LIGHT, filter: FilterType.L, count: 10, exposure_s: 60 }] },
}) as Observation;

/** A finished target, then two that are not, with finished ones between. */
const mixed = () => [
    observation('a', 'M 1', 'complete', 7), observation('b', 'M 2'), observation('c', 'M 3', 'complete', 7),
    observation('d', 'M 4'), observation('e', 'M 5'),
];

/**
 * Renders the row.
 * @param observations Tonight's observations, in order.
 * @param night More of the schedule, such as its events.
 * @param overrides Props that a test sets itself.
 * @return The props the row got.
 */
function renderRow(
    observations: Observation[],
    night: Partial<ObservationSchedule> = {},
    overrides: Partial<React.ComponentProps<typeof ExecutionQueue>> = {}
) {
    const props: React.ComponentProps<typeof ExecutionQueue> = {
        tonight: { id: 's1', night: '2026-10-25', observations, ...night } as ObservationSchedule,
        onRemove: vi.fn(), onEdit: vi.fn(), onReorder: vi.fn(),
        ...overrides,
    };
    render(<ExecutionQueue {...props} />);
    return props;
}

/** The names of the cards and waits in the row, in the order they are drawn. */
const rowOrder = () => Array.from(document.querySelectorAll('.queue-list > [role="group"]'))
    .map((element) => element.getAttribute('aria-label'));

/** A session that can be told to park but runs nothing. */
const idle = { state: 'idle', controls_locked: false, can: { start: true, pause: false, skip: false, stop: false, park: true } };

beforeEach(() => { app.session = null; });

/** What the row shows. */
describe('ExecutionQueue finished targets', () => {
    /** A finished card goes, with its wait; failed, partly done and waiting cards stay in order. */
    it('has no card and no wait for a finished target', () => {
        renderRow([
            observation('a', 'M 1', 'complete', 7), observation('b', 'M 2', 'incomplete'),
            observation('c', 'M 3', 'complete', 7), observation('d', 'M 4', 'running'), observation('e', 'M 5'),
        ]);
        expect(rowOrder()).toEqual(['Gap of 5 min', 'M 2', 'Gap of 5 min', 'M 4', 'Gap of 5 min', 'M 5']);
    });

    /** The card under way stays until the session leaves it, even once its pictures are all there. */
    it('keeps the card of the target the session is on', () => {
        app.session = {
            ...idle, state: 'running', controls_locked: true, step_label: 'Guiding',
        };
        renderRow([observation('a', 'M 1', 'complete'), observation('b', 'M 2', 'complete')], {
            night_events: [
                { kind: 'target', state: 'done', observation_id: 'a' },
                { kind: 'target', state: 'running', observation_id: 'b' },
            ],
        } as Partial<ObservationSchedule>);
        expect(rowOrder()).toEqual(['M 2']);
        expect(screen.getByRole('group', { name: 'M 2' })).toHaveAttribute('aria-current', 'step');
    });

    /** With dark time left, its block is all the row holds. */
    it('shows only the dark time left when every target is finished', () => {
        renderRow([observation('a', 'M 1', 'complete'), observation('b', 'M 2', 'complete')], {
            night_events: [{ kind: 'dark', state: 'next', duration_s: 3600 }],
        } as Partial<ObservationSchedule>);
        expect(rowOrder()).toEqual(['1 h of darkness left']);
        expect(screen.queryByText('Nothing planned for tonight')).not.toBeInTheDocument();
    });

    /** With no dark time left either, the row's usual empty words show. */
    it('says nothing is planned when every target is finished and the dark is over', () => {
        renderRow([observation('a', 'M 1', 'complete')]);
        expect(rowOrder()).toEqual([]);
        expect(screen.getByText('Nothing planned for tonight')).toBeInTheDocument();
    });

    /** Darks still to take are something planned, so no empty words show beside their card. */
    it('shows the Darks card alone when only darks are left', () => {
        renderRow([observation('a', 'M 1', 'complete')], {
            night_darks: [{ exposure_s: 300, count: 20, frames_taken: 0 }],
        } as Partial<ObservationSchedule>);
        expect(rowOrder()).toEqual(['Calibration']);
        expect(screen.queryByText('Nothing planned for tonight')).not.toBeInTheDocument();
    });

    /** The title bar and the sort button still speak of the whole night. */
    it('counts hidden targets for the title bar and Auto sort', () => {
        app.session = { ...idle, night_ends_at: '2026-10-26T05:00:00' };
        renderRow([{ ...observation('a', 'M 1', 'complete'), remaining: null } as Observation], {}, { onSchedule: vi.fn() });
        expect(screen.getByText(/^Done about /)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Auto sort' })).toBeEnabled();
        expect(screen.getByRole('button', { name: 'Start' })).toBeEnabled();
    });
});

/** A new order with cards that are not shown. */
describe('ExecutionQueue order with finished targets', () => {
    const dataTransfer = () => ({ effectAllowed: '', dropEffect: '' });

    /**
     * Drags one card onto another and drops it.
     * @param from The name of the card taken.
     * @param onto The name of the card whose place it takes.
     */
    function drag(from: string, onto: string) {
        const carried = dataTransfer();
        const card = screen.getByRole('group', { name: from });
        fireEvent.pointerDown(card.querySelector('.queue-card__name')!);
        fireEvent.dragStart(card, { dataTransfer: carried });
        fireEvent.dragEnter(screen.getByRole('group', { name: onto }), { dataTransfer: carried });
        fireEvent.drop(card, { dataTransfer: carried });
        fireEvent.dragEnd(card, { dataTransfer: carried });
    }

    /** A card dragged earlier lands before the one it was held over, and every id is sent. */
    it('saves every id when a card is dragged earlier', () => {
        const props = renderRow(mixed());
        drag('M 5', 'M 2');
        expect(rowOrder().filter((name) => !name!.startsWith('Gap'))).toEqual(['M 5', 'M 2', 'M 4']);
        expect(vi.mocked(props.onReorder).mock.calls).toEqual([[['a', 'e', 'b', 'c', 'd']]]);
    });

    /** A card dragged later lands after the one it was held over. */
    it('saves every id when a card is dragged later', () => {
        const props = renderRow(mixed());
        drag('M 2', 'M 5');
        expect(rowOrder().filter((name) => !name!.startsWith('Gap'))).toEqual(['M 4', 'M 5', 'M 2']);
        expect(vi.mocked(props.onReorder).mock.calls).toEqual([[['a', 'c', 'd', 'e', 'b']]]);
    });

    /** One press of the arrow moves past a hidden target to the next card. */
    it('moves a card past a hidden target by keyboard, keeps focus and says its place among the cards', () => {
        const props = renderRow(mixed());
        const card = screen.getByRole('group', { name: 'M 2' });
        card.focus();
        fireEvent.keyDown(card, { key: 'ArrowRight', altKey: true });
        expect(vi.mocked(props.onReorder).mock.calls).toEqual([[['a', 'c', 'd', 'b', 'e']]]);
        expect(screen.getByRole('group', { name: 'M 2' })).toHaveFocus();
        expect(screen.getByText('M 2 is now 2 of 3')).toBeInTheDocument();
    });

    /** The first card shown cannot move earlier, though a hidden target stands before it. */
    it('does not move the first card shown before a hidden target', () => {
        const props = renderRow(mixed());
        fireEvent.keyDown(screen.getByRole('group', { name: 'M 2' }), { key: 'ArrowLeft', altKey: true });
        expect(props.onReorder).not.toHaveBeenCalled();
    });
});
