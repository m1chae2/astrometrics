/**
 * @fileoverview Centralized global React Context and State Reducer for Astrometrics.
 * Consolidates real-time WebSockets events and aggregates telemetry states.
 * Aligns with the Google TypeScript Style Guide.
 */

import React, { createContext, useContext, useState, useEffect, useCallback, useMemo, useRef, ReactNode } from 'react';
import { socketClient } from '../utils/socketClient';
import { UI_EVENTS, LibraryClaimStatus, SystemHealth, SystemState, TelescopeStatus, ProcessingJob, SystemAlert } from '../types/backendTypes';
import { getSystemConfig } from '../services/systemService';
import { emit as emitEvent } from '../utils/eventBus';
import { useObservingSession, type ObservingSession } from '../hooks/useObservingSession';
import { announceJobEnded } from '../services/imaging/followJob';
import { toProcessingJob, type JobKind } from '../services/imaging/jobRecords';

/**
 * Deep-equality check for plain JSON-shaped telemetry payloads (arrays and
 * objects of primitives). The backend's telemetry loop rebroadcasts the full
 * system state every tick whether or not anything changed, so this lets
 * `setState` bail out and keep the previous reference instead of forcing
 * every consumer of this context to re-render on an unchanged pulse.
 */
function isEqualPulse(a: unknown, b: unknown): boolean {
    if (a === b) return true;
    try {
        return JSON.stringify(a) === JSON.stringify(b);
    } catch {
        return false;
    }
}

const defaultLibraryClaimStatus: LibraryClaimStatus = { read_only: false, holder_process_id: null, holder_command: '' };

export interface AstrometricsContextValue {
    /** Telecope pulse status */
    telescope: TelescopeStatus;
    /**
     * Full detail (including progress) for jobs currently active anywhere in
     * the app, shared so feature hooks (stacking, analysis, ...) can read
     * live job progress without each running their own polling loop against
     * the same backend data.
     */
    activeJobs: (ProcessingJob & JobKind)[];
    /** Diagnostic system health metrics */
    health: SystemHealth;
    /** Who holds the library claim; the backend is read-only while another program does */
    library: LibraryClaimStatus;
    /** Real-time WebSocket connection status */
    connected: boolean;
    /** What the user must act on now, as the backend decides it */
    alerts?: SystemAlert[];
    /** The observing session, or null before the backend has reported it. */
    session?: ObservingSession | null;
    /** False until the backend has sent the system state on this connection. */
    hasSystemState?: boolean;
    /** System configuration data */
    config: Record<string, Record<string, any>>;
    /** Refetches the system configuration from the backend */
    refetchConfig: () => Promise<void>;
}

const defaultTelescopeState: TelescopeStatus = {
    ra: "00 00 00",
    dec: "+00 00 00",
    altitude: "0.0",
    azimuth: "0.0",
    tracking_status: "Idle",
    connection_status: "Disconnected",
    temperature: "0.0",
    humidity: "0.0",
    filter: null,
    focuser_position: 0
};

const defaultHealthState: SystemHealth = {
    resources: {
        system_ram_usage_percent: 0.0,
        vram_status: "Unknown"
    },
    indi: {
        status: "Disconnected"
    }
};

const AstrometricsContext = createContext<AstrometricsContextValue | undefined>(undefined);

interface AstrometricsProviderProps {
    children: ReactNode;
}

export const AstrometricsProvider: React.FC<AstrometricsProviderProps> = ({ children }) => {
    const [telescope, setTelescope] = useState<TelescopeStatus>(defaultTelescopeState);
    const [activeJobs, setActiveJobs] = useState<(ProcessingJob & JobKind)[]>([]);
    const [health, setHealth] = useState<SystemHealth>(defaultHealthState);
    const [library, setLibrary] = useState<LibraryClaimStatus>(defaultLibraryClaimStatus);
    const [alerts, setAlerts] = useState<SystemAlert[]>([]);
    const [connected, setConnected] = useState<boolean>(() => socketClient.isConnected());
    const [hasSystemState, setHasSystemState] = useState(false);
    const session = useObservingSession();
    const [config, setConfig] = useState<Record<string, Record<string, any>>>({});

    const refetchConfig = useCallback(async () => {
        try {
            const data = await getSystemConfig();
            setConfig(data);
        } catch (err) {
            console.error("Failed to load config", err);
        }
    }, []);

    useEffect(() => {
        refetchConfig();

        const handleConfigChange = () => {
            refetchConfig();
        };

        window.addEventListener('astrometrics:configChange', handleConfigChange);

        // Handle WebSocket connection states
        let hasLostConnection = false;
        const onConnected = () => {
            setConnected(true);
            // A job may have ended meanwhile, and its message is not sent again.
            if (hasLostConnection) emitEvent('targetsUpdated', {});
            hasLostConnection = false;
        };
        const onDisconnected = () => {
            hasLostConnection = true;
            setConnected(false);
            setHasSystemState(false);
        };

        socketClient.on('connected', onConnected);
        socketClient.on('disconnected', onDisconnected);

        // The socket may already be open (for example after a remount), in
        // which case no 'connected' event will come. Read its state now.
        setConnected(socketClient.isConnected());

        // Ensure active connection is run
        socketClient.connect();

        // Listen for unified backend telemetry updates
        const onAction = (action: string, payload: any) => {
            if (action === UI_EVENTS['job:ended'] && payload) {
                // The one message that a job is over. An open view of its target reads its data again.
                announceJobEnded(payload);
                if (payload.target_id) emitEvent('targetsUpdated', { id: payload.target_id });
                return;
            }
            if (action === UI_EVENTS.system_state_update && payload) {
                const state = payload as SystemState;
                setHasSystemState(true);
                // The backend rebroadcasts the whole state every tick regardless of
                // whether anything changed; bail out per-field instead of calling
                // setState unconditionally, so unrelated tabs/views don't re-render
                // every couple of seconds while the app sits idle.
                if (state.telescope) {
                    setTelescope((prev) => (isEqualPulse(prev, state.telescope) ? prev : state.telescope));
                }
                if (state.processing) {
                    const jobs = state.processing.map(toProcessingJob);
                    setActiveJobs((prev) => (isEqualPulse(prev, jobs) ? prev : jobs));
                }
                if (state.library) {
                    setLibrary((prev) => (isEqualPulse(prev, state.library) ? prev : state.library));
                }
                // Null means the backend cannot tell yet, so nothing changes.
                if (state.alerts) {
                    setAlerts((prev) => (isEqualPulse(prev, state.alerts) ? prev : state.alerts as SystemAlert[]));
                }
                if (state.health) {
                    setHealth((prev) => (isEqualPulse(prev, state.health) ? prev : state.health as unknown as SystemHealth));
                }
            }
        };

        socketClient.on('action', onAction);

        return () => {
            window.removeEventListener('astrometrics:configChange', handleConfigChange);
            socketClient.off('connected', onConnected);
            socketClient.off('disconnected', onDisconnected);
            socketClient.off('action', onAction);
        };
        // refetchConfig is useCallback([]), so it never changes identity and
        // this effect still runs exactly once; listing it satisfies the
        // exhaustive-deps rule without altering subscription behaviour.
    }, [refetchConfig]);

    // The taskbar or dock shows how far the running jobs are.
    useEffect(() => {
        const app = window.astrometrics?.app;
        if (activeJobs.length === 0) {
            app?.setProgress(0, 'none');
            return;
        }
        const fractions = activeJobs
            .filter((job) => typeof job.progress_total === 'number' && job.progress_total > 0)
            .map((job) => Math.min(1, Math.max(0, (job.progress_current ?? 0) / (job.progress_total as number))));
        if (fractions.length === 0) {
            // Jobs are active but haven't reported a progress fraction yet.
            app?.setProgress(1, 'indeterminate');
            return;
        }
        app?.setProgress(fractions.reduce((sum, fraction) => sum + fraction, 0) / fractions.length, 'normal');
    }, [activeJobs]);

    const value: AstrometricsContextValue = useMemo(() => ({
        telescope,
        activeJobs,
        health,
        library,
        alerts,
        connected,
        session,
        hasSystemState,
        config,
        refetchConfig,
    }), [telescope, activeJobs, health, library, alerts, connected, session, hasSystemState, config,
        refetchConfig]);

    return (
        <AstrometricsContext.Provider value={value}>
            {children}
        </AstrometricsContext.Provider>
    );
};

/**
 * Hook to consume the centralized Astrometrics telemetry and connection state.
 * @throws Error if used outside AstrometricsProvider.
 */
export const useAstrometrics = (): AstrometricsContextValue => {
    const context = useContext(AstrometricsContext);
    if (context === undefined) {
        throw new Error('useAstrometrics must be used within an AstrometricsProvider');
    }
    return context;
};

/**
 * Like `useAstrometrics`, but returns `undefined` outside an AstrometricsProvider
 * instead of throwing, for small components that only read a setting.
 */
export const useOptionalAstrometrics = (): AstrometricsContextValue | undefined => useContext(AstrometricsContext);
