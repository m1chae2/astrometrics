/**
 * @file useStackingJob.ts
 * @description Hook for managing image stacking jobs and frame summaries.
 */
import { useState, useEffect, useMemo, useRef } from 'react';
import { processTarget, cancelProcessing, fetchJobs } from '../../common/services/imaging/processingService';
import {
    ProcessStatus,
    ProcessingJob
} from '../../common/types/backendTypes';
import { useGroupedFrameStats } from './useGroupedFrameStats';
import { reportError } from '../../common/utils/reportError';
import { emitToast } from '../../common/utils/emitToast';
import { useTargetContext } from '../../common/context/TargetContext';
import { useOnValueChange } from './useOnValueChange';
import { useAstrometrics } from '../../common/context/AstrometricsContext';
import { useJobLog } from './useJobLog';
import { useJobEndWatcher } from '../../common/fitsViewer/hooks/useJobEndWatcher';
import { onJobEnded } from '../../common/services/imaging/followJob';
import { isListedJob } from '../../common/services/imaging/jobRecords';
import { announceFinishedStack } from '../utils/announceFinishedStack';

/** One light-frame group: its gain (null when not known), exposure in seconds and frame count. */
export type LightFrameRow = [number | null, number, number];

export interface StackingJobResult {
    lightFrames: LightFrameRow[];
    /** Whether the light-frame summary for the selected target is still being fetched. */
    isLoadingFrames: boolean;
    logLines: string[];
    isProcessing: boolean;
    /** Why the last stacking job failed (its own message), or `null`. */
    processingError: string | null;
    /** Stacks frames. */
    startProcessing: (imageFiles?: string[]) => Promise<void>;
    cancelProcessingJob: () => Promise<void>;
    clearLogs: () => void;
    appendLog: (line: string) => void;
    refreshFrames: () => void;
    jobHistory: ProcessingJob[];
    loadingHistory: boolean;
    onSelectJob: (job: ProcessingJob) => void;
    activeJobId: string | null;
    setActiveJobId: (jobId: string | null) => void;
    /** Jobs of any type for the selected target that are running right now (from the app-wide active-jobs feed). */
    targetActiveJobs: ProcessingJob[];
}

/**
 * Keeps one target's stacking state: its light frames, the running job, its log
 * and (once asked for) the job history.
 *
 * @param selectedTarget The target to follow.
 * @param shouldFetch Whether to read from the library at all (false for a target that is not local).
 * @param historyWanted Whether the job history and the last job's log are on screen (the Analysis
 *   tab). They are only read once this is true, because nothing else shows them.
 */
export function useStackingJob(
    selectedTarget: string,
    shouldFetch: boolean = true,
    historyWanted: boolean = true
): StackingJobResult {
    const { invalidate } = useTargetContext();
    const { activeJobs } = useAstrometrics();
    const [isProcessing, setIsProcessing] = useState<boolean>(false);
    const [processingError, setProcessingError] = useState<string | null>(null);
    /** The job this hook started and is watching to its end: the last one, when it started two. */
    const [watchedJobId, setWatchedJobId] = useState<string | null>(null);
    /** The Luminance job, when the spectra have a job of their own after it. */
    const [leadJobId, setLeadJobId] = useState<string | null>(null);
    const [activeJobId, setActiveJobId] = useState<string | null>(null);
    const [jobHistory, setJobHistory] = useState<ProcessingJob[]>([]);
    const [loadingHistory, setLoadingHistory] = useState<boolean>(false);
    // The app-wide active-jobs feed (AstrometricsContext `activeJobs`) is the
    // one signal that a job started or finished. Jobs of any type for this
    // target that are running right now are shown at the top of the list.
    const targetActiveJobs = useMemo(
        () => activeJobs.filter((job) => job.target_id === selectedTarget),
        [activeJobs, selectedTarget]
    );
    const targetActiveJobIds = useMemo(
        () => targetActiveJobs.map((job) => job.id).sort().join(','),
        [targetActiveJobs]
    );
    // A job is running when the app-wide feed lists it or its record says it started. This
    // looks at the job record only, never at the kind of job.
    const followedJobIsRunning = activeJobId !== null && (
        targetActiveJobs.some((job) => job.id === activeJobId)
        || jobHistory.some((job) => job.id === activeJobId && job.status === 'started')
        || isProcessing
    );
    /** Shows the log of the job on screen: live while it runs, whole when it is over. */
    const jobLog = useJobLog(activeJobId, followedJobIsRunning);
    const setLogLines = (lines: string[]) => { if (lines.length === 0) jobLog.clear(); };
    /** The running-job ids seen last time, to notice when one starts or finishes. */
    const previousActiveJobIds = useRef<string>('');
    /** Ids of running jobs already seen for this target, so each new one is followed once. */
    const followedStartedJobIds = useRef<Set<string>>(new Set());

    /** The target whose job history and log were already read, so a refresh keeps the shown log. */
    const historyLoadedForTarget = useRef<string | null>(null);

    // Clear state only when the target really changes, not when the display is shown again.
    useOnValueChange(selectedTarget, () => {
        setLogLines([]);
        setIsProcessing(false);
        setProcessingError(null);
        setWatchedJobId(null);
        setLeadJobId(null);
        previousActiveJobIds.current = '';
        followedStartedJobIds.current = new Set();
        historyLoadedForTarget.current = null;
    });

    // Read the job history and the latest job's log, but only once the Analysis
    // tab (the only place they show) has been opened. Without this, every open of
    // the display paid for two reads nobody could see.
    useEffect(() => {
        if (!selectedTarget || !historyWanted) return;
        let mounted = true;
        setLoadingHistory(true);
        // First, try to find the latest job for this target
        fetchJobs(selectedTarget).then(jobs => {
            if (!mounted) return;
            setJobHistory(jobs);
            setLoadingHistory(false);
            // jobs are sorted by createdAt DESC in backend; scope to
            // stacking so an in-flight analysis job for this target
            // isn't mistaken for a stacking job (see Global Process
            // Monitoring below for why that scoping matters).
            const latestJob = jobs.find(j => j.job_type === 'stacking');
            // When the display is shown again, only the list is refreshed. The log the
            // user picked and the job being followed stay as they are.
            if (historyLoadedForTarget.current === selectedTarget) return;
            historyLoadedForTarget.current = selectedTarget;
            if (latestJob) {
                setIsProcessing(latestJob.status === 'started');
                setActiveJobId(latestJob.id);
            } else {
                setActiveJobId(null);
            }
        }).catch(err => {
            if (mounted) setLoadingHistory(false);
            console.warn("Failed to fetch jobs for target:", err);
        });
        return () => { mounted = false; };
    }, [selectedTarget, historyWanted]);

    // The light-frame summary is kept per target and reload counts (see useGroupedFrameStats), so
    // showing the display again or going back to a target already opened shows it at once with no
    // new call. `isLoadingFrames` is true on the very render the read becomes wanted (for example
    // when `shouldFetch` flips true once the shared target list confirms the target is local), so
    // the app boot readiness check in ImageProcessingDisplay.tsx never reads a false "done".
    const groupedFrames = useGroupedFrameStats(selectedTarget, shouldFetch);
    const isLoadingFrames = groupedFrames.isLoading;
    const lightFrames = useMemo<LightFrameRow[]>(
        () => (groupedFrames.groups ?? []).map((group) => [group.gain ?? null, group.exposure_s, group.count]),
        [groupedFrames.groups]
    );

    // The app-wide list of running jobs also holds those started elsewhere, such as by a script.
    useEffect(() => {
        if (!selectedTarget) return;

        // Scoped to stacking jobs only: useAnalysisJob owns its own
        // isAnalyzing/activeAnalysisJobId state and log stream, so an
        // in-flight analysis job must not also flip stacking's isProcessing
        // (which would start a second, redundant poller against the same
        // job's log).
        // Of two stacking jobs in order (Luminance, then spectra) the older one is at work.
        const activeJob = activeJobs
            .filter((j) => j.target_id === selectedTarget && j.job_type === 'stacking')
            .sort((first, second) => String(first.created_at).localeCompare(String(second.created_at)))[0];
        setIsProcessing(!!activeJob);

        if (activeJob) {
            setActiveJobId(activeJob.id);
        } else {
            // A job of another kind (preview, check-stack, analysis) that has just started is
            // followed too, once, so its log shows live without a click.
            // A job no list shows, such as an automatic download, is not followed either.
            const started = activeJobs.find(
                (j) => j.target_id === selectedTarget && isListedJob(j) && !followedStartedJobIds.current.has(j.id)
            );
            if (started) setActiveJobId(started.id);
        }
        for (const job of activeJobs) {
            if (job.target_id === selectedTarget) followedStartedJobIds.current.add(job.id);
        }
    }, [selectedTarget, activeJobs]);


    // Reload the history whenever the set of running jobs changes: a new id
    // means a job started, a missing id means one finished. The first value
    // after a target change is skipped because the target-change effect
    // above already loads the history.
    useEffect(() => {
        if (!selectedTarget) return;
        const previous = previousActiveJobIds.current;
        previousActiveJobIds.current = targetActiveJobIds;
        if (previous === targetActiveJobIds) return;
        // Until the history is on screen it is not kept up to date; it is read
        // when it is first wanted.
        if (!historyWanted) return;
        let mounted = true;
        fetchJobs(selectedTarget).then((jobs) => {
            if (mounted) setJobHistory(jobs);
        }).catch(() => { /* Ignore */ });
        return () => { mounted = false; };
    }, [selectedTarget, targetActiveJobIds, historyWanted]);

    // Any stacking job of this target that ends, whoever started it, may have made a new stack.
    useEffect(() => {
        if (!selectedTarget) return undefined;
        return onJobEnded((job) => {
            if (job.target_id !== selectedTarget || job.job_type !== 'stacking') return;
            // The same work has succeeded, so an older failure no longer counts.
            if (job.status === 'completed') setProcessingError(null);
            // What the backend says the user must know, such as a Luminance that was not solved.
            const warning = job.output_metrics?.user_warning;
            if (job.status === 'completed' && typeof warning === 'string') {
                emitToast(warning, 'warning', 'stackingJob');
            }
            // Only the restacked target's kept reads are read again.
            invalidate('frames', [selectedTarget]);
            void announceFinishedStack(job);
        });
    }, [selectedTarget, invalidate]);

    // The job started here: leave the busy state, and show why it failed.
    useJobEndWatcher(watchedJobId, (job) => {
        setWatchedJobId(null);
        if (job.status === 'failed') {
            setProcessingError(job.message || 'The stacking job failed.');
        }
        setIsProcessing(false);
    });

    // The Luminance job that runs before the spectra: only its failure is shown here.
    useJobEndWatcher(leadJobId, (job) => {
        setLeadJobId(null);
        if (job.status === 'failed') {
            setProcessingError(job.message || 'The stacking job failed.');
        }
    });

    const startProcessing = async (imageFiles?: string[]) => {
        if (!selectedTarget) return;
        setLogLines([]);
        // Forget the previous job so its log is not streamed while we wait
        // for the new job's id.
        setActiveJobId(null);
        setProcessingError(null);
        setIsProcessing(true);
        try {
            const result = await processTarget(selectedTarget, imageFiles);
            if (result && result.job_id) {
                setActiveJobId(result.job_id);
                setWatchedJobId(result.spectra_job_id ?? result.job_id);
                setLeadJobId(result.spectra_job_id ? result.job_id : null);
            }
        } catch (err) {
            setIsProcessing(false);
            reportError(err, 'startProcessing');
        }
    };

    const cancelProcessingJob = async () => {
        if (!selectedTarget) return;
        try {
            const result = await cancelProcessing(selectedTarget);
            // A job that runs in another program keeps running: say so and keep showing it.
            if (result && result.status === 'other_process' && result.message) {
                emitToast(result.message, 'warning', 'cancelProcessingJob');
                return;
            }
            setIsProcessing(false);
        } catch (err) { /* Reported by API */ }
    };

    return {
        lightFrames,
        isLoadingFrames,
        logLines: jobLog.lines,
        isProcessing,
        processingError,
        startProcessing,
        cancelProcessingJob,
        clearLogs: () => setLogLines([]),
        appendLog: jobLog.appendLocal,
        refreshFrames: () => invalidate('frames', [selectedTarget]),
        jobHistory,
        loadingHistory,
        onSelectJob: (job: ProcessingJob) => {
            setActiveJobId(job.id);
        },
        activeJobId,
        setActiveJobId,
        targetActiveJobs
    };
}
