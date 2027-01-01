/**
 * @file test_imagingCardFinish.test.tsx
 * @description Tests of the ✕ on a card of tonight whose target has pictures: it finishes the target,
 * at once when nothing of it is being taken, also while a session runs, and after a question when it is.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ImagingCard } from '../ImagingCard';
import type { Observation } from '../../common/types/backendTypes';
import type { ObservingSession } from '../../common/hooks/useObservingSession';

vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ activeJobs: [], processing: [], connected: true, session: null }),
}));

const onRemove = vi.fn();
const onFinish = vi.fn();

/** An observation of M 57 that has pictures, so its plan is fixed. */
function withPictures(status: string): Observation {
    return {
        id: 'one', target_id: 'M 57', status, is_plan_fixed: true, light_frames: 40, light_frames_taken: 14,
        remaining: {},
        plan: { exposures: [{ frame_type: 'LIGHT', filter: 'L', exposure_s: 60, count: 10 }] },
    } as unknown as Observation;
}

/** Renders one card. */
function renderCard(
    status: string, more: { isLocked?: boolean; canEndCurrent?: boolean; live?: ObservingSession } = {},
) {
    render(<ImagingCard observation={withPictures(status)} onRemove={onRemove} onFinish={onFinish}
        onEdit={vi.fn()} {...more} />);
}

const cross = () => screen.queryByRole('button', { name: 'Finish M 57' });

describe('the ✕ of a target with pictures', () => {
    beforeEach(() => vi.clearAllMocks());

    it('finishes it at once while nothing of it is being taken', async () => {
        renderCard('incomplete');
        await userEvent.click(cross()!);
        expect(onFinish).toHaveBeenCalledWith('one');
        expect(onRemove).not.toHaveBeenCalled();
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('asks first while that target is being taken, and says what is lost', async () => {
        const live = { state: 'running', step: 'imaging', controls_locked: true } as unknown as ObservingSession;
        renderCard('running', { isLocked: true, canEndCurrent: true, live });
        await userEvent.click(cross()!);
        const dialog = screen.getByRole('dialog', { name: 'Finish M 57?' });
        expect(dialog).toHaveTextContent('14 of 40 pictures taken. The current one is lost.');
        expect(within(dialog).getByRole('button', { name: 'Cancel' })).toBeEnabled();
        expect(onFinish).not.toHaveBeenCalled();
        await userEvent.click(within(dialog).getByRole('button', { name: 'Finish' }));
        expect(onFinish).toHaveBeenCalledWith('one');
    });

    it.each([['aligning', 'running'], ['imaging', 'paused']])(
        'says nothing is lost while no picture is exposed: %s, %s', async (step, state) => {
            const live = { state, step, controls_locked: true } as unknown as ObservingSession;
            renderCard('running', { isLocked: true, canEndCurrent: true, live });
            await userEvent.click(cross()!);
            expect(screen.getByRole('dialog')).toHaveTextContent('14 of 40 pictures taken.');
            expect(screen.getByRole('dialog')).not.toHaveTextContent('lost');
        });

    it('finishes another target while a session runs', async () => {
        renderCard('incomplete', { isLocked: true, canEndCurrent: true });
        await userEvent.click(cross()!);
        expect(onFinish).toHaveBeenCalledWith('one');
    });

    it('lets a row of a later target be picked while a session runs', async () => {
        const onEditRow = vi.fn();
        const later = { ...withPictures('planned'), is_plan_fixed: false } as Observation;
        render(<ImagingCard observation={later} isLocked onRemove={onRemove} onEdit={vi.fn()}
            onEditRow={onEditRow} />);
        await userEvent.click(screen.getByRole('button', { name: /^Edit row 1 of M 57/ }));
        expect(onEditRow).toHaveBeenCalled();
    });

    it('is off for the current target while the session cannot let it go', () => {
        renderCard('running', { isLocked: true, canEndCurrent: false });
        expect(cross()).toBeDisabled();
    });

    it('is gone once the target is complete', () => {
        renderCard('complete');
        expect(cross()).not.toBeInTheDocument();
    });
});
