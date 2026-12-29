/**
 * @file IngestionJobsContext.tsx
 * @description Keeps frame downloads from the telescope running and finishing
 * no matter which display is on screen.
 *
 * A download is a backend job. Someone has to ask the backend how it is doing
 * every second, and when it ends someone has to make sure the target exists,
 * refresh the lists and select the target. That work used to happen inside the
 * Observatory Manager. A hidden display can be paused (React `Activity`), so
 * the work now lives here, in a provider that is always running. The
 * Observatory Manager and the calibration library only read the job's state
 * (through `useIngestionManager`) and start or reset it.
 *
 * Each place that can start a download owns one "channel" (a short name), so
 * two places never mix up their jobs.
 */
import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { followJob } from '../services/imaging/followJob';
import { fetchIngestStatus } from '../services/imaging/ingestionService';
import { createTarget, fetchTargetObject } from '../services/targetService';
import { emit as emitEvent } from '../utils/eventBus';
import { reportError } from '../utils/reportError';
import { emitToast } from '../utils/emitToast';
import { useAstrometrics } from './AstrometricsContext';
import { useTargetContext } from './TargetContext';
import { invalidateTargetReads } from '../queries/targetReadQueryKeys';

/** The channel the Observatory Manager's Download Frames window uses. */
export const OBSERVATORY_INGESTION_CHANNEL = 'observatory';
/** The channel the calibration library's ingest window uses. */
export const CALIBRATION_INGESTION_CHANNEL = 'calibration';
/** The name that stands for dark, bias and flat frames in place of a target, in lower case. */
const CALIBRATION_TARGET_NAME = 'calibration';

/** What the app knows about one download. */
export interface IngestionJob {
    /** The backend job id, or null when nothing was started. */
    jobId: string | null;
    /** The target the frames are downloaded for. */
    targetName: string;
    /** `idle`, `queued`, `running`, `completed` or `failed`. */
    status: string;
    /** The backend's short progress text. */
    progress: string;
    /** The backend's log lines (plus any the app added). */
    logs: string[];
}

/** The state of a channel that has no download. */
export const IDLE_INGESTION_JOB: IngestionJob = Object.freeze({
    jobId: null,
    targetName: '',
    status: 'idle',
    progress: '',
    logs: [],
}) as IngestionJob;

interface IngestionJobsContextValue {
    /** The download of each channel (a channel with none is absent). */
    jobs: Readonly<Record<string, IngestionJob>>;
    /** Starts following a backend job on a channel. */
    trackJob: (channel: string, jobId: string, targetName: string, status?: string) => void;
    /** Forgets the download of a channel. */
    resetJob: (channel: string) => void;
    /** Adds one line to a channel's log (for errors the app itself found). */
    appendLog: (channel: string, line: string) => void;
}

const IngestionJobsContext = createContext<IngestionJobsContextValue | undefined>(undefined);

/** Tells whether a status means the job is over. */
const isFinished = (status: string): boolean => ['completed', 'failed', 'cancelled'].includes(status);

/**
 * Provider that follows every frame download and finishes it.
 * Place it inside `TargetProvider` and `QueryClientProvider`, outside the displays.
 *
 * @param props.children The app below it.
 */
export const IngestionJobsProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
    const [jobs, setJobs] = useState<Record<string, IngestionJob>>({});
    const jobsRef = useRef(jobs);
    useEffect(() => {
        jobsRef.current = jobs;
    });
    const queryClient = useQueryClient();
    const { setSelectedTarget, setPendingTarget, selectedTarget } = useTargetContext();
    // The selection now, and the selection when each job started, so a finished
    // download only moves the selection if the user has not moved on.
    const selectedTargetRef = useRef<string>(selectedTarget ?? '');
    useEffect(() => {
        selectedTargetRef.current = selectedTarget ?? '';
    });
    const selectionAtStartRef = useRef<Map<string, string>>(new Map());
    // Keep the newest target actions in a ref so the finish step below always
    // uses the current ones without restarting the polling.
    const targetActionsRef = useRef({ setSelectedTarget, setPendingTarget });
    useEffect(() => {
        targetActionsRef.current = { setSelectedTarget, setPendingTarget };
    });
    const trackJob = useCallback((channel: string, jobId: string, targetName: string, status = 'running') => {
        selectionAtStartRef.current.set(jobId, selectedTargetRef.current);
        setJobs((previous) => ({
            ...previous,
            [channel]: { jobId, targetName, status, progress: '', logs: [] },
        }));
    }, []);

    const resetJob = useCallback((channel: string) => {
        setJobs((previous) => {
            if (!(channel in previous)) return previous;
            const next = { ...previous };
            delete next[channel];
            return next;
        });
    }, []);

    const appendLog = useCallback((channel: string, line: string) => {
        setJobs((previous) => {
            const current = previous[channel] ?? IDLE_INGESTION_JOB;
            return { ...previous, [channel]: { ...current, logs: [...current.logs, line] } };
        });
    }, []);

    /**
     * Runs when a download ends well. Frames for the calibration library only
     * need its counts and health read again. Frames for a target make sure the
     * target has a record, refresh the lists and select the target (only if the
     * selection is still what it was when the download started; otherwise a toast
     * offers to open the target).
     *
     * @param channel The channel that finished.
     * @param targetName "Calibration", or the target the frames were downloaded for.
     * @param jobId The backend job id.
     */
    const finishJob = useCallback(
        async (channel: string, targetName: string, jobId: string) => {
            if (targetName.trim().toLowerCase() === CALIBRATION_TARGET_NAME) {
                void queryClient.invalidateQueries({ queryKey: ['calibrationLibrary'] });
                void queryClient.invalidateQueries({ queryKey: ['calibrationHealth'] });
                // New calibration frames can change the calibration matches of every target.
                void invalidateTargetReads(queryClient);
                return;
            }
            try {
                const existing = await fetchTargetObject(targetName);
                if (!existing) await createTarget(targetName);
            } catch {
                try {
                    await createTarget(targetName);
                } catch (error) {
                    reportError(new Error(`Failed to ensure target ${targetName} exists: ${error}`), 'backend');
                }
            }
            // New frames change the target list, the camera summary and what the
            // telescope still has to send. Those reads stay fresh for 30 s, so
            // they are marked stale here. The target list and camera summary are
            // not read here: the `targetsUpdated` event below makes the mounted list
            // read them once. A list that is not on screen reads them when it is shown.
            // The event names this target, so only its kept reads (frame
            // statuses, grouped frames) are read again; other targets keep theirs.
            void queryClient.invalidateQueries({ queryKey: ['targetList'], refetchType: 'none' });
            void queryClient.invalidateQueries({ queryKey: ['targetCameraIndex'], refetchType: 'none' });
            void queryClient.invalidateQueries({ queryKey: ['remoteTargets'] });
            const actions = targetActionsRef.current;
            emitEvent('targetsUpdated', { id: targetName });
            const selectionAtStart = selectionAtStartRef.current.get(jobId) ?? '';
            selectionAtStartRef.current.delete(jobId);
            if (selectedTargetRef.current === selectionAtStart || selectedTargetRef.current === targetName) {
                actions.setSelectedTarget(targetName);
                actions.setPendingTarget(targetName);
            } else {
                // The user moved on to another target: do not pull them back.
                emitToast(`Frames for ${targetName} are downloaded`, 'info', 'download', {
                    action: {
                        label: 'Open',
                        run: () => {
                            targetActionsRef.current.setSelectedTarget(targetName);
                            targetActionsRef.current.setPendingTarget(targetName);
                        },
                    },
                });
            }
        },
        [queryClient]
    );

    /** Reads the progress and the log of a download. */
    const readProgress = useCallback(async (channel: string, jobId: string) => {
        try {
            const { progress, logs } = await fetchIngestStatus(jobId);
            setJobs((previous) => {
                const current = previous[channel];
                // The channel was reset or restarted while we waited.
                if (!current || current.jobId !== jobId) return previous;
                return { ...previous, [channel]: { ...current, progress, logs: logs || [] } };
            });
        } catch (error) {
            // A short network blip is normal, and the next change of the job reads again.
            console.debug('Download progress not read', error);
        }
    }, []);

    // The app-wide list of running jobs changes as a download gets on.
    const { activeJobs } = useAstrometrics();
    useEffect(() => {
        for (const [channel, job] of Object.entries(jobsRef.current)) {
            if (activeJobs.some((active) => active.id === job.jobId)) void readProgress(channel, job.jobId as string);
        }
    }, [activeJobs, readProgress]);

    // Follow every download to its end, whichever display is shown.
    const activeSignature = Object.entries(jobs)
        .filter(([, job]) => job.jobId && !isFinished(job.status))
        .map(([channel, job]) => `${channel}:${job.jobId}`)
        .join('|');
    useEffect(() => {
        const stops = Object.entries(jobsRef.current)
            .filter(([, job]) => job.jobId && !isFinished(job.status))
            .map(([channel, { jobId, targetName }]) => followJob(jobId as string, (ended) => {
                setJobs((previous) => (previous[channel]?.jobId === jobId
                    ? { ...previous, [channel]: { ...previous[channel], status: ended.status } }
                    : previous));
                void readProgress(channel, ended.id);
                if (ended.status === 'completed') void finishJob(channel, targetName, ended.id);
                // A download that fails during a night needs the user.
                if (ended.status === 'failed') {
                    emitToast(`Frame download for ${targetName} failed`, 'error', 'download', { notify: true });
                }
            }));
        return () => stops.forEach((stop) => stop());
    }, [activeSignature, finishJob, readProgress]);

    const value = useMemo(
        () => ({ jobs, trackJob, resetJob, appendLog }),
        [jobs, trackJob, resetJob, appendLog]
    );
    return <IngestionJobsContext.Provider value={value}>{children}</IngestionJobsContext.Provider>;
};

/**
 * Reads and controls the downloads.
 *
 * @return The jobs and the functions to start, reset and log them.
 */
export const useIngestionJobs = (): IngestionJobsContextValue => {
    const context = useContext(IngestionJobsContext);
    if (!context) {
        throw new Error('useIngestionJobs must be used within an IngestionJobsProvider');
    }
    return context;
};
