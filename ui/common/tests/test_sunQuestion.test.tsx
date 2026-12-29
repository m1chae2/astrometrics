/**
 * @file test_sunQuestion.test.tsx
 * @description Tests of the questions about the Sun: one box before a Start or a slew that needs a yes,
 * and nothing sent on Cancel.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { SunQuestionDialog } from '../components/SunQuestionDialog';
import { beginImagingSession } from '../services/sequencerService';
import { slewTelescope, slewToTarget } from '../services/telescope/motionService';
import { callBackend } from '../services/backendApi';
import { BackendError } from '../services/backendError';

vi.mock('../services/backendApi', () => ({ callBackend: vi.fn() }));
vi.mock('../utils/emitToast', () => ({ emitToast: vi.fn() }));

const refusal = (details: Record<string, unknown>) => new BackendError({ code: 'conflict', message: 'No.', details });
/** The parameters of each call made. */
const sent = () => vi.mocked(callBackend).mock.calls.map(([method, params]) => [method, params]);
const box = () => screen.findByRole('dialog');
const press = async (name: string) => userEvent.click(screen.getByRole('button', { name }));

describe('the questions about the Sun', () => {
    beforeEach(() => {
        vi.mocked(callBackend).mockReset().mockResolvedValue(true as never);
        render(<SunQuestionDialog />);
    });

    it('starts at once when nothing needs a yes', async () => {
        await act(() => beginImagingSession({}));
        expect(sent()).toEqual([['sequencer:begin', {}]]);
        expect(screen.queryByRole('dialog')).toBeNull();
    });

    it('asks before a Start in daylight, and Cancel sends nothing', async () => {
        const started = beginImagingSession({ start_needs_daylight: true });
        expect(await box()).toHaveAccessibleName('The Sun is up. Begin imaging now?');
        expect(screen.queryByText(/solar filter/)).toBeNull();
        await press('Cancel');
        await started;
        expect(callBackend).not.toHaveBeenCalled();
    });

    it('asks once for both, in one box', async () => {
        const started = beginImagingSession({ start_needs_daylight: true, start_needs_solar_filter: true });
        expect(await box()).toHaveTextContent('Is a solar filter on both telescopes?');
        await press('Filters are on');
        await started;
        expect(sent()).toEqual([['sequencer:begin', { in_daylight: true, solar_filter_attached: true }]]);
    });

    it('shows the same box for a refusal that says what is missing', async () => {
        vi.mocked(callBackend).mockRejectedValueOnce(refusal({ solar_filter: true, near_sun: ['Sun'] }));
        const started = beginImagingSession();
        expect(await box()).toHaveAccessibleName('Is a solar filter on both telescopes?');
        await press('Filters are on');
        await started;
        expect(sent()[1]).toEqual(['sequencer:begin', { solar_filter_attached: true }]);
    });

    it('passes another refusal on', async () => {
        vi.mocked(callBackend).mockRejectedValue(refusal({}));
        await expect(beginImagingSession()).rejects.toThrow('No.');
    });

    it.each([
        ['coordinates', () => slewTelescope(5, 20), { ra: 5, dec: 20 }],
        ['a target', () => slewToTarget('Sun'), { target_id: 'Sun' }],
    ])('asks only the filter question before a slew to %s near the Sun', async (_, slew, params) => {
        vi.mocked(callBackend).mockRejectedValueOnce(refusal({ confirm: 'solar_filter' }));
        const moved = slew();
        expect(await box()).toHaveAccessibleName('Is a solar filter on both telescopes?');
        await press('Filters are on');
        expect(await moved).toBe(true);
        expect(sent()[1][1]).toEqual({ ...params, solar_filter_attached: true });
    });

    it('does not slew on Cancel', async () => {
        vi.mocked(callBackend).mockRejectedValueOnce(refusal({ confirm: 'solar_filter' }));
        const moved = slewTelescope(5, 20);
        await box();
        await press('Cancel');
        expect(await moved).toBe(false);
        expect(callBackend).toHaveBeenCalledTimes(1);
    });
});
