/**
 * @file test_sessionFailures.test.tsx
 * @description Tests that a failed session, a Start that took nothing and a refused button are told once.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { emitToast } from '../utils/emitToast';
import { forgetSessionFailure, tellRefusal, tellSessionFailure } from '../utils/sessionFailures';

vi.mock('../utils/emitToast', () => ({ emitToast: vi.fn() }));

const SINCE = '2026-10-25T21:00:00Z';

describe('sessionFailures', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        window.localStorage.clear();
    });

    it('tells a failure once, also after a reload', () => {
        tellSessionFailure(SINCE, 'No plan.');
        tellSessionFailure(SINCE, 'No plan.');
        expect(vi.mocked(emitToast).mock.calls).toEqual([['The session failed: No plan.', 'error', 'sequencer']]);
    });

    it('tells the next failure after the session no longer reports one', () => {
        tellSessionFailure(SINCE, 'No guiding.');
        forgetSessionFailure();
        tellSessionFailure(SINCE, 'No guiding.');
        expect(emitToast).toHaveBeenCalledTimes(2);
    });

    it('says that a Start which took nothing could not start', () => {
        tellSessionFailure(SINCE, 'You skipped everything that was left, so there is nothing to take.', true);
        expect(vi.mocked(emitToast).mock.calls).toEqual([[
            'Could not start: You skipped everything that was left, so there is nothing to take.',
            'error', 'sequencer',
        ]]);
    });

    it('does not tell again what the refused button said', () => {
        tellRefusal('Could not start: The mount is parked.');
        tellSessionFailure(SINCE, 'The mount is parked.');
        expect(emitToast).toHaveBeenCalledTimes(1);
    });
});
