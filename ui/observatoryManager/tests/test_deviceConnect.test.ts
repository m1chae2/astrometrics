/**
 * @fileoverview Tests of what the app makes of a setting sent to a device: a device that took it, with a step
 * after it that failed, is not also reported as a device that did not take it.
 */

import { describe, expect, it, vi } from 'vitest';

const callBackendMock = vi.fn();

vi.mock('../../common/services/backendApi', () => ({
    callBackend: (...args: unknown[]) => callBackendMock(...args),
}));

import { BackendError } from '../../common/services/backendError';
import { setIndiProperty } from '../../common/services/telescope/deviceService';

/** A failed call with the given facts. */
function failure(details: Record<string, unknown>): BackendError {
    return new BackendError({ code: 'hardware', message: 'PHD2 did not connect to it.', details });
}

describe('setIndiProperty', () => {
    /** PHD2 refusing does not mean that the camera refused; the plain error is shown by callBackend. */
    it('counts a setting as taken when only the step after it failed', async () => {
        callBackendMock.mockRejectedValueOnce(failure({ setting_taken: true }));
        expect(await setIndiProperty('Guide', 'CONNECTION', 'On', 'CONNECT')).toBe(true);
    });

    /** Any other failure stays a setting that was not taken. */
    it('counts any other failure as not taken', async () => {
        callBackendMock.mockRejectedValueOnce(failure({})).mockRejectedValueOnce(new Error('no answer'));
        expect(await setIndiProperty('Guide', 'CONNECTION', 'On', 'CONNECT')).toBe(false);
        expect(await setIndiProperty('Guide', 'CONNECTION', 'On', 'CONNECT')).toBe(false);
    });
});
