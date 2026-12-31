/**
 * @file test_executionQueueDarksOnly.test.tsx
 * @description Tests of an observation that plans only dark frames. No picture of its target is planned,
 * so the Observation Schedule gives it no card: the Darks card stands for it, edits its rows and takes
 * them out, and the observation stays in the night.
 */
import React from 'react';
import { afterEach, describe, it, expect, vi } from 'vitest';
import { render, screen, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ExecutionQueue } from '../ExecutionQueue';
import { liveCardId } from '../liveCard';
import { darkRowSource, isCalibrationOnly } from '../observationModel';
import { useDeselect } from '../hooks/useDeselect';
import { FilterType, FrameType, Observation, ObservationSchedule } from '../../common/types/backendTypes';

vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ session: null }),
}));

/** A dark row and a row of light pictures. */
const dark = { frame_type: FrameType.DARK, count: 20, exposure_s: 600 };
const light = { frame_type: FrameType.LIGHT, filter: FilterType.L, count: 10, exposure_s: 60 };

/** Builds an observation of tonight from its rows. */
const observation = (
    id: string, targetId: string, exposures: object[], extra: Partial<Observation> = {}
): Observation => ({
    id, target_id: targetId, status: 'planned', night: '2026-10-25', plan: { exposures },
    light_frames: exposures.includes(light) ? 10 : 0, light_frames_taken: 0, ...extra,
} as Observation);

const m81 = observation('a', 'M 81', [light]);
const ngc = observation('d', 'NGC 2903', [dark]);
const m13 = observation('b', 'M 13', [light, dark]);
const nightDarks = [{ exposure_s: 600, count: 20, frames_taken: 0 }];

/** A night of the given observations. The backend lists one with nothing to take as a target that is done. */
const night = (observations: Observation[], extra: Partial<ObservationSchedule> = {}): ObservationSchedule => ({
    id: 's1', night: '2026-10-25', revision: 1, observations, night_darks: nightDarks, checklist: [],
    night_events: [{ kind: 'target', state: 'done', observation_id: 'd', duration_s: 0 }],
    ...extra,
} as ObservationSchedule);

/** Renders the strip with defaults that tests override. */
function renderQueue(overrides: Partial<React.ComponentProps<typeof ExecutionQueue>> = {}) {
    const props: React.ComponentProps<typeof ExecutionQueue> = {
        tonight: night([m81, ngc, m13]), onRemove: vi.fn(), onEdit: vi.fn(), onReorder: vi.fn(),
        onRemoveDarks: vi.fn(), onEditRow: vi.fn(), ...overrides,
    };
    render(<ExecutionQueue {...props} />);
    return props;
}

/** The names of the cards in the row, in order. */
const cardNames = () => Array.from(
    document.querySelectorAll('.queue-list > .imaging-card'), (card) => card.getAttribute('aria-label')
);
const darksCard = () => screen.getByRole('group', { name: 'Calibration' });

afterEach(() => {
    delete (Element.prototype as Partial<Element>).scrollIntoView;
});

describe('an observation that plans only darks', () => {
    it('is told apart from one with lights, or with no rows', () => {
        expect(isCalibrationOnly(ngc)).toBe(true);
        expect(isCalibrationOnly(m13)).toBe(false);
        expect(isCalibrationOnly(observation('e', 'M 33', []))).toBe(false);
    });

    it('has no card, no time and no setup or gap card, and one with lights keeps its own', () => {
        renderQueue();
        expect(cardNames()).toEqual(['M 81', 'M 13', 'Calibration']);
        expect(screen.queryByText('NGC 2903')).not.toBeInTheDocument();
        expect(screen.queryByText('1 min')).not.toBeInTheDocument();
        expect(document.querySelectorAll('.queue-gap, .queue-setup')).toHaveLength(0);
    });

    it('has no setup or gap card for a backend that names a wait before it', () => {
        renderQueue({ tonight: night([m81, { ...ngc, gap_before_min: 30 }], { night_events: [] }) });
        expect(document.querySelectorAll('.queue-gap, .queue-setup')).toHaveLength(0);
    });

    it('leaves the darkness and the Darks card, and no empty words, when the night holds only such ones', () => {
        const darkness = { kind: 'dark', state: 'next', duration_s: 7200 };
        renderQueue({ tonight: night([ngc], { night_events: [darkness] as ObservationSchedule['night_events'] }) });
        expect(screen.getByRole('group', { name: '2 h of darkness left' })).toBeInTheDocument();
        expect(cardNames()).toEqual(['Calibration']);
        expect(within(darksCard()).getByRole('progressbar')).toHaveAttribute('aria-valuetext', '0 of 20');
        expect(within(darksCard()).getByRole('button', { name: 'Remove Calibration' })).toBeEnabled();
        expect(screen.queryByText(/Nothing/)).not.toBeInTheDocument();
    });

    it('is passed over by a move by keyboard, which keeps it in the saved order and the focus on the card', () => {
        const props = renderQueue();
        fireEvent.keyDown(screen.getByRole('group', { name: 'M 81' }), { key: 'ArrowRight', altKey: true });
        expect(props.onReorder).toHaveBeenCalledWith(['d', 'b', 'a']);
        expect(cardNames()).toEqual(['M 13', 'M 81', 'Calibration']);
        expect(screen.getByText('M 81 is now 2 of 2')).toBeInTheDocument();
        expect(screen.getByRole('group', { name: 'M 81' })).toHaveFocus();
    });

    it('stays in the saved order when a card is dragged past it', () => {
        const props = renderQueue();
        const carried = { effectAllowed: '', dropEffect: '' };
        const moved = screen.getByRole('group', { name: 'M 81' });
        fireEvent.pointerDown(moved.querySelector('.queue-card__name')!);
        fireEvent.dragStart(moved, { dataTransfer: carried });
        fireEvent.dragEnter(screen.getByRole('group', { name: 'M 13' }), { dataTransfer: carried });
        fireEvent.drop(document.querySelector('.queue-list')!, { dataTransfer: carried });
        expect(props.onReorder).toHaveBeenCalledWith(['d', 'b', 'a']);
    });

    it('does not stop the row following the event under way', () => {
        const scrolled = vi.fn();
        Element.prototype.scrollIntoView = scrolled;
        const setup = { kind: 'setup', state: 'running', observation_id: 'b', duration_s: 300, step: 'Aligning' };
        const target = { kind: 'target', state: 'next', observation_id: 'b', duration_s: 600 };
        renderQueue({ tonight: night([ngc, m13], {
            night_events: [setup, target] as ObservationSchedule['night_events'],
        }) });
        expect(scrolled.mock.contexts[0]).toBe(document.querySelector('[data-running="true"]'));
    });

    it('loads its row into the planner from the Darks card, before the same row of a target', async () => {
        const props = renderQueue();
        await userEvent.click(within(darksCard()).getByRole('button', { name: 'Edit row 1 of Calibration: 20 × 600 s Dark' }));
        expect(props.onEditRow).toHaveBeenCalledWith(ngc, 0);
        expect(props.onEdit).not.toHaveBeenCalled();
    });

    it('marks the row of the Darks card that is loaded', () => {
        renderQueue({ editingRow: { id: 'd', index: 0 } });
        expect(within(darksCard()).getByRole('button', { name: /^Edit row 1/ })).toHaveAttribute('aria-pressed', 'true');
    });

    it('leaves a row of the Darks card as text when its plan cannot change', () => {
        renderQueue({ tonight: night([{ ...ngc, is_plan_fixed: true }]) });
        expect(within(darksCard()).getByText('20 × 600 s Dark')).toBeInTheDocument();
        expect(within(darksCard()).queryByRole('button', { name: /^Edit/ })).not.toBeInTheDocument();
    });

    it('is never the card under way', () => {
        const running = { ...ngc, status: 'running' } as Observation;
        expect(liveCardId([running, m81], [], null)).toBeUndefined();
        expect(liveCardId([running, m81], [], 'NGC 2903')).toBeUndefined();
    });

    it('takes its row from the observation that asks for the most when no plan is only darks', () => {
        const more = observation('c', 'M 51', [light, { ...dark, count: 30 }]);
        expect(darkRowSource(nightDarks[0], [m13, more])).toEqual({ observation: more, index: 1 });
        expect(darkRowSource({ ...nightDarks[0], gain: 100 }, [m13, more])).toBeNull();
    });
});

/** A selection with a Darks card beside it, to press on. */
const Selection: React.FC<{ clear: () => void }> = ({ clear }) => {
    useDeselect(true, false, clear);
    return (
        <div className="imaging-card" aria-label="Calibration">
            <button type="button" className="exposure-rows__pick">20 × 600 s</button>
        </div>
    );
};

describe('a press on a row of the Darks card', () => {
    it('does not clear the selection first', () => {
        const clear = vi.fn();
        render(<Selection clear={clear} />);
        fireEvent.pointerDown(screen.getByRole('button'));
        expect(clear).not.toHaveBeenCalled();
    });
});
