/**
 * @file test_useObservingSession.test.tsx
 * @description Tests of useObservingSession: the first value comes from `sequencer:status`, later
 * ones from the system state broadcast, and the computer is kept awake only while a session runs.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { useObservingSession } from '../hooks/useObservingSession';
import { callBackend } from '../services/backendApi';

vi.mock('../services/backendApi', () => ({ callBackend: vi.fn() }));
const socket = vi.hoisted(() => ({ listeners: {} as Record<string, (...values: unknown[]) => void> }));
vi.mock('../utils/socketClient', () => ({
    socketClient: {
        on: (name: string, listener: (...values: unknown[]) => void) => { socket.listeners[name] = listener; },
        off: (name: string) => { delete socket.listeners[name]; },
        isConnected: () => true,
    },
}));

/** Sends a system state broadcast that carries a session. */
const broadcast = (controlsLocked: boolean, state: string) => act(() => {
    socket.listeners.action('system_state_update', { session: { state, controls_locked: controlsLocked } });
});

describe('useObservingSession', () => {
    const keepAwake = vi.fn();

    beforeEach(() => {
        vi.clearAllMocks();
        window.astrometrics = { app: { setPowerSaveBlocker: keepAwake } } as never;
        vi.mocked(callBackend).mockResolvedValue({ state: 'idle', controls_locked: false } as never);
    });

    afterEach(() => { delete window.astrometrics; });

    it('reads the state once, then follows the broadcast', async () => {
        const { result } = renderHook(() => useObservingSession());
        await waitFor(() => expect(result.current?.state).toBe('idle'));
        expect(callBackend).toHaveBeenCalledWith('sequencer:status', {}, { silent: true });
        broadcast(true, 'running');
        expect(result.current?.state).toBe('running');
    });

    it('keeps the computer awake while a session runs and lets it sleep after', async () => {
        const { result, unmount } = renderHook(() => useObservingSession());
        await waitFor(() => expect(result.current).not.toBeNull());
        expect(keepAwake).not.toHaveBeenCalled();
        broadcast(true, 'running');
        broadcast(true, 'pausing');
        expect(keepAwake.mock.calls).toEqual([[true]]);
        broadcast(false, 'paused');
        expect(keepAwake.mock.calls).toEqual([[true], [false]]);
        unmount();
        expect(keepAwake).toHaveBeenCalledTimes(2);
    });
});
