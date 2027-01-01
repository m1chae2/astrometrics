/**
 * @file useObservingSession.ts
 * @description Reads the observing session the backend reports, and keeps this computer awake while
 * one runs.
 *
 * The first value comes from `sequencer:status`, asked each time the connection opens. After that the
 * `system_state_update` broadcast sends it, under `session`, whenever it changes. The backend decides
 * which buttons are on, so this hook adds nothing of its own. The app's provider calls it once;
 * screens read `session` from `useAstrometrics`.
 */
import { useEffect, useState } from 'react';
import { callBackend } from '../services/backendApi';
import { socketClient } from '../utils/socketClient';
import { forgetSessionFailure, tellSessionFailure } from '../utils/sessionFailures';
import type { SessionActions, SessionExposure, SessionState } from '../types/backendTypes';

/** Where the session stands. */
export type SessionPhase = 'idle' | 'running' | 'pausing' | 'paused' | 'stopping' | 'done' | 'offline';

/** What the telescope does while a session runs. */
export type SessionStep = 'moving' | 'aligning' | 'focusing' | 'guiding' | 'imaging' | 'dithering' | 'waiting' | 'parking';

/** The session as the backend sends it. */
export interface ObservingSession extends SessionState {
    state: SessionPhase;
    step?: SessionStep | null;
    exposure?: SessionExposure | null;
    can: Required<SessionActions>;
    controls_locked: boolean;
    /** What a Start would need confirmed, from a backend that says. */
    start_needs_daylight?: boolean;
    start_needs_solar_filter?: boolean;
    start_near_sun?: string[];
}

/** How long a failure waits before it is told. */
const FAILURE_WAIT_MS = 500;

/**
 * Follows the session and holds the computer awake while it runs.
 * @return The session, or null before the backend has reported it.
 */
export function useObservingSession(): ObservingSession | null {
    const [session, setSession] = useState<ObservingSession | null>(null);

    useEffect(() => {
        let isCurrent = true;
        /** Counts the broadcasts, so a slow first read does not replace a newer state. */
        let received = 0;

        /** Asks for the state once. */
        const readOnce = async () => {
            const before = received;
            try {
                const state = await callBackend('sequencer:status', {}, { silent: true });
                if (isCurrent && state && before === received) setSession(state as ObservingSession);
            } catch {
                // Not reachable is a status; the connection chip shows it.
            }
        };

        /** Takes the session out of a system state broadcast. */
        const onAction = (action: string, payload: { session?: ObservingSession | null }) => {
            if (action !== 'system_state_update' || !payload?.session) return;
            received += 1;
            const next = payload.session;
            setSession((previous) => (JSON.stringify(previous) === JSON.stringify(next) ? previous : next));
        };

        socketClient.on('action', onAction);
        socketClient.on('connected', readOnce);
        if (socketClient.isConnected()) void readOnce();
        return () => {
            isCurrent = false;
            socketClient.off('action', onAction);
            socketClient.off('connected', readOnce);
        };
    }, []);

    // A session that failed goes to the app's notifications. A moment's wait lets the message of the
    // button that was refused come first, so one failure is not told twice.
    const failed = session?.failed;
    const refused = session?.refused;
    const since = session?.since ?? '';
    const message = session?.message ?? '';
    useEffect(() => {
        if (failed === false) forgetSessionFailure();
        if (!failed) return undefined;
        const timer = setTimeout(() => tellSessionFailure(since, message, refused), FAILURE_WAIT_MS);
        return () => clearTimeout(timer);
    }, [failed, refused, since, message]);

    const isRunning = !!session?.controls_locked;
    useEffect(() => {
        if (!isRunning) return;
        window.astrometrics?.app?.setPowerSaveBlocker?.(true);
        return () => window.astrometrics?.app?.setPowerSaveBlocker?.(false);
    }, [isRunning]);

    return session;
}
