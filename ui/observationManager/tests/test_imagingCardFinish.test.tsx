/**
 * @file test_imagingCardFinish.test.tsx
 * @description Tests of the ✕ on a card of tonight whose target has pictures: it finishes the target,
 * at once when nothing of it is being taken, and after a question when it is.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ImagingCard } from '../ImagingCard';
import type { Observation } from '../../common/types/backendTypes';

vi.mock('../../common/context/AstrometricsContext', () => ({
    useAstrometrics: () => ({ activeJobs: [], processing: [], connected: true, session: null }),
}));

const onRemove = vi.fn();
const onFinish = vi.fn();

/** An observation of M 57 that has pictures, so its plan is fixed. */
function withPictures(status: string): Observation {
    return {
        id: 'one', target_id: 'M 57', status, is_plan_fixed: true,
        plan: { exposures: [{ frame_type: 'LIGHT', filter: 'L', exposure_s: 60, count: 10 }] },
    } as unknown as Observation;
}

/** Renders one card. */
function renderCard(status: string, more: { isLocked?: boolean; canEndCurrent?: boolean } = {}) {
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

    it('asks first while that target is being taken', async () => {
        renderCard('running', { isLocked: true, canEndCurrent: true });
        await userEvent.click(cross()!);
        const dialog = screen.getByRole('dialog', { name: 'Finish for Tonight' });
        expect(dialog).toHaveTextContent('Stop taking M 57? It is marked finished with the pictures it has.');
        expect(onFinish).not.toHaveBeenCalled();
        await userEvent.click(within(dialog).getByRole('button', { name: 'Finish' }));
        expect(onFinish).toHaveBeenCalledWith('one');
    });

    it.each([
        ['another target while a session runs', 'incomplete', { isLocked: true, canEndCurrent: true }],
        ['the current one while it cannot be ended', 'running', { isLocked: true, canEndCurrent: false }],
    ])('is off for %s', (_case, status, more) => {
        renderCard(status, more);
        expect(cross()).toBeDisabled();
    });

    it('is gone once the target is complete', () => {
        renderCard('complete');
        expect(cross()).not.toBeInTheDocument();
    });
});
