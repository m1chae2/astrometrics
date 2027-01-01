/**
 * @file test_executionQueueStop.test.tsx
 * @description Tests of the session buttons in the Execution Queue strip, for each state of the
 * session: which are on and what Start and Pause read, that Next target and Stop ask first, that Park
 * acts at once, and that a refusal goes to the notifications, and that no sentence stands above the cards.
 * The question after Stop also offers to take the darks, only while the backend says darks are missing.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ExecutionQueue } from '../ExecutionQueue';
import {
    beginImagingSession, pauseImagingSession, skipImagingTarget, stopImagingSession, takeSessionDarks,
} from '../../common/services/sequencerService';
import type { ObservingSession, SessionPhase } from '../../common/hooks/useObservingSession';
import { emitToast } from '../../common/utils/emitToast';

vi.mock('../../common/utils/emitToast', () => ({ emitToast: vi.fn() }));

vi.mock('../../common/services/sequencerService', () => ({
    beginImagingSession: vi.fn(),
    pauseImagingSession: vi.fn(),
    skipImagingTarget: vi.fn(),
    stopImagingSession: vi.fn(),
    takeSessionDarks: vi.fn(),
}));

/** What the mocked app state answers. */
const app = vi.hoisted(() => ({ session: null as unknown }));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ activeJobs: [], processing: [], connected: true, session: app.session }),
}));

type Can = ObservingSession['can'];
const NONE: Can = { start: false, pause: false, skip: false, stop: false, park: false, take_darks: false };

/** The buttons the backend turns on in each state, with what Start and Pause read. */
const STATES: [SessionPhase, Partial<Can>, string, string][] = [
    ['idle', { start: true, park: true }, 'Start', 'Pause'],
    ['running', { pause: true, skip: true, stop: true, park: true }, 'Start', 'Pause'],
    ['pausing', { start: true, skip: true, stop: true, park: true }, 'Resume', 'Pausing after this picture'],
    ['paused', { start: true, stop: true, park: true }, 'Resume', 'Pause'],
    ['stopping', { park: true }, 'Start', 'Pause'],
    ['done', { park: true }, 'Start', 'Pause'],
    ['offline', { park: true }, 'Start', 'Pause'],
];

/** Builds a session in a state. */
function sessionIn(state: SessionPhase, can: Partial<Can>, more: Partial<ObservingSession> = {}): ObservingSession {
    return {
        state, can: { ...NONE, ...can }, controls_locked: ['running', 'pausing', 'stopping'].includes(state), ...more,
    };
}

/** Renders an empty strip; the buttons do not depend on the queue. */
function renderStrip() {
    render(<ExecutionQueue tonight={null} onRemove={vi.fn()} onEdit={vi.fn()} onReorder={vi.fn()} />);
}

const button = (name: string) => screen.getByRole('button', { name });

describe('ExecutionQueue session buttons', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        app.session = sessionIn('running', { pause: true, skip: true, stop: true, park: true }, {
            target_id: 'M 81', target_name: 'M 81', next_target_name: 'M 13',
        });
    });

    it.each(STATES)('turns on what the backend says while %s', (state, can, startLabel, pauseLabel) => {
        app.session = sessionIn(state, can);
        renderStrip();
        const expected = { ...NONE, ...can };
        const names: [string, keyof Can][] = [
            [startLabel, 'start'], [pauseLabel, 'pause'], ['Next target', 'skip'], ['Stop', 'stop'], ['Park', 'park'],
        ];
        for (const [name, key] of names) {
            expect((button(name) as HTMLButtonElement).disabled, name).toBe(!expected[key]);
        }
    });

    it('leaves only Stop and Park on before the backend has reported the session', () => {
        app.session = null;
        renderStrip();
        expect(button('Start')).toBeDisabled();
        expect(button('Stop')).toBeEnabled();
        expect(button('Park')).toBeEnabled();
    });

    it('starts and pauses without asking', async () => {
        app.session = sessionIn('idle', { start: true, pause: true });
        renderStrip();
        await userEvent.click(button('Start'));
        await userEvent.click(button('Pause'));
        expect(beginImagingSession).toHaveBeenCalledTimes(1);
        expect(pauseImagingSession).toHaveBeenCalledTimes(1);
    });

    it('parks at once', async () => {
        renderStrip();
        await userEvent.click(button('Park'));
        expect(vi.mocked(stopImagingSession).mock.calls).toEqual([[true]]);
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('asks once before it stops or goes to the next target', async () => {
        renderStrip();
        await userEvent.click(button('Stop'));
        expect(stopImagingSession).not.toHaveBeenCalled();
        await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Stop' }));
        expect(vi.mocked(stopImagingSession).mock.calls).toEqual([[false]]);
        await userEvent.click(button('Next target'));
        const dialog = screen.getByRole('dialog', { name: 'Next target' });
        expect(dialog).toHaveTextContent('M 81 ends for tonight, and M 13 starts.');
        await userEvent.click(within(dialog).getByRole('button', { name: 'Next target' }));
        // The target on screen goes along, so a late press cannot end the next one.
        expect(vi.mocked(skipImagingTarget).mock.calls).toEqual([['M 81']]);
    });

    it('offers to stop and take the darks only while darks are missing', async () => {
        renderStrip();
        await userEvent.click(button('Stop'));
        expect(screen.queryByRole('button', { name: 'Stop and Take Calibration' })).not.toBeInTheDocument();
    });

    it('stops and takes the darks from the question after Stop', async () => {
        app.session = sessionIn('running', { stop: true, take_darks: true });
        renderStrip();
        await userEvent.click(button('Stop'));
        await userEvent.click(button('Stop and Take Calibration'));
        expect(takeSessionDarks).toHaveBeenCalledTimes(1);
        expect(stopImagingSession).not.toHaveBeenCalled();
    });

    it('does nothing when the user keeps imaging', async () => {
        renderStrip();
        await userEvent.click(button('Stop'));
        await userEvent.click(button('Keep imaging'));
        expect(stopImagingSession).not.toHaveBeenCalled();
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it.each(['Stopped by you.', 'Paused by you.', 'The night is finished.', 'Every observation is complete.'])(
        'does not put into words what the user knows: %s', (message) => {
            app.session = sessionIn('idle', { start: true }, { message });
            renderStrip();
            expect(screen.queryByText(message)).toBeNull();
        });

    it('tells a refused button in the notifications, not above the cards', async () => {
        app.session = sessionIn('running', { park: true }, { message: 'The session could not be ended.' });
        vi.mocked(stopImagingSession).mockRejectedValue(new Error('not safe'));
        renderStrip();
        await userEvent.click(button('Park'));
        expect(emitToast).toHaveBeenCalledWith('Could not park the telescope: not safe', 'error', 'sequencer');
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
        expect(screen.queryByText(/could not|Could not park/)).not.toBeInTheDocument();
    });

    it('puts no sentence above the cards for a failed session or a night it did not send', () => {
        app.session = sessionIn('running', {}, {
            failed: true, message: 'The telescope did not take the plan.', target_name: 'Comet', step_label: 'Aligning',
        });
        renderStrip();
        expect(screen.queryByText(/did not take the plan|Comet/)).not.toBeInTheDocument();
    });

    it('says on the darks card that they were not taken', () => {
        app.session = sessionIn('idle', {}, { target_name: 'Calibration' });
        const night_darks = [{ exposure_s: 300, count: 20, frames_taken: 0 }];
        const tonight = { id: 's1', night: '2026-10-25', revision: 1, observations: [], night_darks, checklist: [] };
        render(<ExecutionQueue tonight={tonight as never} onRemove={vi.fn()} onEdit={vi.fn()} onReorder={vi.fn()} />);
        expect(screen.getByRole('group', { name: 'Calibration' })).toHaveTextContent('Not taken');
        expect(screen.queryByText(/The darks were not taken/)).not.toBeInTheDocument();
    });

    it('shows the step, the pictures and the time left on the running card', () => {
        app.session = sessionIn('running', {}, {
            target_id: 'M 81', step: 'imaging', step_label: 'Taking pictures', remaining_s: 600,
            exposure: { filter: 'L', exposure_s: 60, frames_taken: 3, frames_planned: 10 },
        });
        const plan = { exposures: [{ frameType: 'LIGHT', filter: 'L', count: 10, exposureS: 60 }] };
        const observations = [{ id: 'p1', target_id: 'M 81', status: 'planned', night: '2026-10-25', plan, light_frames: 10 }];
        const tonight = { id: 's1', night: '2026-10-25', revision: 1, observations, checklist: [] };
        render(<ExecutionQueue tonight={tonight as never} onRemove={vi.fn()} onEdit={vi.fn()} onReorder={vi.fn()} />);
        // The chip says the step, once.
        expect(screen.getByText('Taking pictures')).toBeInTheDocument();
        // The count and the time are in the same places as on every card.
        expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuetext', '0 of 10');
    });

    it('shows the backend\'s words for the step on the running card', () => {
        app.session = sessionIn('running', {}, { target_id: 'M 81', step: 'guiding', step_label: 'Calibrating' });
        const observations = [{ id: 'p1', target_id: 'M 81', status: 'running', plan: { exposures: [] } }];
        const tonight = { id: 's1', night: '2026-10-25', revision: 1, observations, checklist: [] };
        render(<ExecutionQueue tonight={tonight as never} onRemove={vi.fn()} onEdit={vi.fn()} onReorder={vi.fn()} />);
        expect(screen.getByText('Calibrating')).toBeInTheDocument();
    });

    it('holds what the telescope has begun, and lets the rest be moved and removed, while a session runs', () => {
        app.session = sessionIn('running', {});
        const begun = {
            id: 'M 81', target_id: 'M 81', status: 'running', is_plan_fixed: true, plan: { exposures: [] },
        };
        const later = { id: 'M 13', target_id: 'M 13', status: 'planned', plan: { exposures: [] } };
        const tonight = { id: 's1', night: '2026-10-25', revision: 1, observations: [begun, later], checklist: [] };
        render(<ExecutionQueue tonight={tonight as never} onRemove={vi.fn()} onEdit={vi.fn()} onReorder={vi.fn()} />);
        expect(button('Finish M 81')).toBeDisabled();
        expect(button('Remove M 13')).toBeEnabled();
        expect(screen.getByRole('group', { name: 'M 81' })).toHaveAttribute('draggable', 'false');
        expect(screen.getByRole('group', { name: 'M 13' })).toHaveAttribute('draggable', 'true');
    });
});

describe('ExecutionQueue with a target in it twice', () => {
    const rows = [{ frameType: 'LIGHT', filter: 'L', count: 10, exposureS: 60 }];
    /** One observation, with frames left unless `left` says none. */
    const item = (id: string, target: string, status: string, left = 10) => ({
        id, target_id: target, status, plan: { exposures: rows },
        light_frames: 10, light_frames_taken: 10 - left, light_left_s: left * 60,
        remaining: {
            time_s: left * 60,
            exposures: [{ filter: 'L', exposure_s: 60, frames_taken: 10 - left, frames_planned: 10, time_s: left * 60 }],
        },
    });
    const cards = () => screen.getAllByRole('group').filter((card) => card.classList.contains('imaging-card'));
    const marks = () => cards().map((card) => (
        card.classList.contains('queue-event--running') && 'running'
    ) || (card.classList.contains('queue-event--paused') && 'paused') || '');
    const draw = (observations: unknown[], night_events: unknown[] = []) => render(
        <ExecutionQueue
            tonight={{ id: 's1', night: '2026-10-25', revision: 1, observations, night_events, checklist: [] } as never}
            onRemove={vi.fn()} onEdit={vi.fn()} onReorder={vi.fn()}
        />
    );
    const session = (state: SessionPhase) => sessionIn(state, {}, {
        target_id: 'M 81', step_label: 'Taking pictures', controls_locked: true,
    });

    it.each(['running', 'paused'] as const)('marks the second one when that is the job, while %s', (state) => {
        app.session = session(state);
        const second = item('c', 'M 81', 'running', 4);
        draw([item('a', 'M 81', 'planned'), item('b', 'M 13', 'planned'), second]);
        expect(marks()).toEqual(['', '', state]);
        expect(screen.getAllByText(state === 'paused' ? 'Paused' : 'Taking pictures')).toHaveLength(1);
    });

    it('marks the one with frames left when two in a row are one job', () => {
        app.session = session('running');
        draw([item('a', 'M 81', 'running', 0), item('b', 'M 81', 'running', 4)]);
        expect(marks()).toEqual(['', 'running']);
        expect(screen.getAllByText('Taking pictures')).toHaveLength(1);
        expect(within(cards()[1]).getByText(/4 min left/)).toBeInTheDocument();
        expect(screen.queryByText('Running')).not.toBeInTheDocument();
    });

    it('follows the night\'s events when no observation is marked, and marks none for darks', () => {
        app.session = session('paused');
        const event = { kind: 'target', state: 'running', observation_id: 'c', duration_s: 60 };
        const observations = [item('a', 'M 81', 'planned'), item('b', 'M 13', 'planned'), item('c', 'M 81', 'planned')];
        const { unmount } = draw(observations, [event]);
        expect(marks()).toEqual(['', '', 'paused']);
        unmount();
        app.session = sessionIn('running', {}, { target_id: 'M 81', target_name: 'Calibration', controls_locked: true });
        draw([item('a', 'M 81', 'running', 0)]);
        expect(marks()).toEqual(['']);
    });
});

describe('ExecutionQueue while it waits for the darks', () => {
    it('asks for the cover once, on the darks card', () => {
        const ask = 'Cover the telescope, then press Resume.';
        app.session = sessionIn('paused', {}, { target_name: 'Calibration', message: ask, controls_locked: true });
        const night_darks = [{ exposure_s: 300, count: 20, frames_taken: 0 }];
        const tonight = { id: 's1', night: '2026-10-25', revision: 1, observations: [], night_darks, checklist: [] };
        render(<ExecutionQueue tonight={tonight as never} onRemove={vi.fn()} onEdit={vi.fn()} onReorder={vi.fn()} />);
        expect(screen.getAllByText(/Cover the telescope/)).toHaveLength(1);
        expect(screen.getByRole('group', { name: 'Calibration' })).toHaveTextContent('Cover the telescope, then press Resume');
    });
});

describe('ExecutionQueue after the darks, with a target added meanwhile', () => {
    /** Draws tonight with every dark taken and the session paused with this sentence. */
    function drawPaused(message: string | null) {
        app.session = sessionIn('paused', {}, { message, controls_locked: true });
        const night_darks = [{ exposure_s: 300, count: 20, frames_taken: 20 }];
        const tonight = { id: 's1', night: '2026-10-25', revision: 1, observations: [], night_darks, checklist: [] };
        render(<ExecutionQueue tonight={tonight as never} onRemove={vi.fn()} onEdit={vi.fn()} onReorder={vi.fn()} />);
        return screen.getByRole('group', { name: 'Calibration' });
    }

    it('asks once to uncover, on the darks card, which is not dimmed', () => {
        const card = drawPaused('Uncover the telescope, then press Resume.');
        expect(screen.getAllByText(/Uncover the telescope/)).toHaveLength(1);
        expect(card).toHaveTextContent('Uncover the telescope, then press Resume');
        expect(within(card).getByText('Paused')).toBeInTheDocument();
        expect(card).toHaveClass('queue-event--paused');
        expect(card).not.toHaveClass('queue-card--past');
    });

    it.each([null, 'The mount did not park.'])('does not ask it in another pause (%s)', (message) => {
        const card = drawPaused(message);
        expect(screen.queryByText(/ncover the telescope/)).not.toBeInTheDocument();
        expect(card).toHaveTextContent('After the targets');
    });
});
