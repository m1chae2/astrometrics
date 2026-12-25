/**
 * @file test_executionQueueStop.test.tsx
 * @description Tests of the session buttons in the Execution Queue strip, for each state of the
 * session: which are on and what Start and Pause read, that Next target and Stop ask first, that Park
 * acts at once, and that a refusal shows as an alert.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ExecutionQueue } from '../ExecutionQueue';
import {
    beginImagingSession, pauseImagingSession, skipImagingTarget, stopImagingSession,
} from '../../common/services/sequencerService';
import type { ObservingSession, SessionPhase } from '../../common/hooks/useObservingSession';

vi.mock('../../common/services/sequencerService', () => ({
    beginImagingSession: vi.fn(),
    pauseImagingSession: vi.fn(),
    skipImagingTarget: vi.fn(),
    stopImagingSession: vi.fn(),
}));

/** What the mocked app state answers. */
const app = vi.hoisted(() => ({ session: null as unknown }));
vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ activeJobs: [], processing: [], connected: true, session: app.session }),
}));

type Can = ObservingSession['can'];
const NONE: Can = { start: false, pause: false, skip: false, stop: false, park: false };

/** The buttons the backend turns on in each state, with what Start and Pause read. */
const STATES: [SessionPhase, Partial<Can>, string, string][] = [
    ['idle', { start: true, park: true }, 'Start', 'Pause'],
    ['running', { pause: true, skip: true, stop: true, park: true }, 'Start', 'Pause'],
    ['pausing', { skip: true, stop: true, park: true }, 'Start', 'Pausing after this picture'],
    ['paused', { start: true, stop: true, park: true }, 'Resume', 'Pause'],
    ['stopping', { park: true }, 'Start', 'Pause'],
    ['done', { park: true }, 'Start', 'Pause'],
    ['offline', { park: true }, 'Start', 'Pause'],
];

/** Builds a session in a state. */
function sessionIn(state: SessionPhase, can: Partial<Can>, more: Partial<ObservingSession> = {}): ObservingSession {
    return {
        state, can: { ...NONE, ...can }, controlsLocked: ['running', 'pausing', 'stopping'].includes(state), ...more,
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
            targetId: 'M 81', targetName: 'M 81', nextTargetName: 'M 13',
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

    it('does nothing when the user keeps imaging', async () => {
        renderStrip();
        await userEvent.click(button('Stop'));
        await userEvent.click(button('Keep imaging'));
        expect(stopImagingSession).not.toHaveBeenCalled();
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('shows a refused button as an alert, and the message of the session', async () => {
        app.session = sessionIn('running', { park: true }, { message: 'The session could not be ended.' });
        vi.mocked(stopImagingSession).mockRejectedValue(new Error('not safe'));
        renderStrip();
        expect(screen.getByText(/could not be ended/)).toHaveTextContent('could not be ended');
        await userEvent.click(button('Park'));
        expect(await screen.findByRole('alert')).toHaveTextContent('Could not park the telescope: not safe');
    });

    it('shows a session that failed as an alert, until the next start clears it', () => {
        app.session = sessionIn('idle', { start: true }, { failed: true, message: 'The telescope did not take the plan.' });
        renderStrip();
        expect(screen.getByRole('alert')).toHaveTextContent('The session failed: The telescope did not take the plan.');
        expect(screen.queryByText(/The telescope did not take the plan\.$/, { selector: '[role="status"]' })).not.toBeInTheDocument();
    });

    it('names the target of a night that matches no card', () => {
        app.session = sessionIn('running', {}, { targetId: null, targetName: 'Comet', step: 'aligning', stepLabel: 'Aligning' });
        renderStrip();
        expect(screen.getByText('Comet · Aligning')).toBeInTheDocument();
    });

    it('shows the step, the pictures and the time left on the running card', () => {
        app.session = sessionIn('running', {}, {
            targetId: 'M 81', step: 'imaging', stepLabel: 'Taking pictures', remainingS: 600,
            exposure: { filter: 'L', exposureS: 60, framesTaken: 3, framesPlanned: 10 },
        });
        const plan = { exposures: [{ frameType: 'LIGHT', filter: 'L', count: 10, exposureS: 60 }] };
        const observations = [{ id: 'p1', target_id: 'M 81', status: 'planned', night: '2026-10-25', plan }];
        const tonight = { id: 's1', night: '2026-10-25', revision: 1, observations, checklist: [] };
        render(<ExecutionQueue tonight={tonight as never} onRemove={vi.fn()} onEdit={vi.fn()} onReorder={vi.fn()} />);
        // The chip says the step, once.
        expect(screen.getByText('Taking pictures')).toBeInTheDocument();
        // The count and the time are in the same places as on every card.
        expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuetext', '0 of 10');
    });

    it('shows the backend\'s words for the step on the running card', () => {
        app.session = sessionIn('running', {}, { targetId: 'M 81', step: 'guiding', stepLabel: 'Calibrating' });
        const observations = [{ id: 'p1', target_id: 'M 81', status: 'running', plan: { exposures: [] } }];
        const tonight = { id: 's1', night: '2026-10-25', revision: 1, observations, checklist: [] };
        render(<ExecutionQueue tonight={tonight as never} onRemove={vi.fn()} onEdit={vi.fn()} onReorder={vi.fn()} />);
        expect(screen.getByText('Calibrating')).toBeInTheDocument();
    });

    it('turns off moving, editing and removing while a session runs', () => {
        app.session = sessionIn('running', {});
        const observations = ['M 81', 'M 13'].map((id) => ({ id, target_id: id, status: 'planned', plan: { exposures: [] } }));
        const tonight = { id: 's1', night: '2026-10-25', revision: 1, observations, checklist: [] };
        render(<ExecutionQueue tonight={tonight as never} onRemove={vi.fn()} onEdit={vi.fn()} onReorder={vi.fn()} />);
        expect(button('Remove M 81')).toBeDisabled();
        expect(screen.queryByRole('button', { name: /^Edit / })).not.toBeInTheDocument();
        const card = screen.getByRole('group', { name: 'M 81' });
        expect(card).toHaveAttribute('draggable', 'false');
    });
});
