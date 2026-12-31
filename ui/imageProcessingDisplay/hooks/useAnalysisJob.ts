/**
 * @file useAnalysisJob.ts
 * @description Hook for managing variability analysis jobs and results.
 */
import { useState, useEffect, useRef, useCallback } from 'react';
import { analyzeTarget, cancelAnalysis, fetchAnalysisResults, type AnalysisStageName } from '../../common/services/imaging/processingService';
import { reportError } from '../../common/utils/reportError';
import { emitToast } from '../../common/utils/emitToast';
import { AnalysisResult, ProcessingJob } from '../../common/types/backendTypes';
import { useOnValueChange } from './useOnValueChange';
import { useAstrometrics } from '../../common/context/AstrometricsContext';
import { onJobEnded } from '../../common/services/imaging/followJob';
import { isStackNamingJob } from '../../common/services/imaging/jobRecords';
import { useJobEndWatcher } from '../../common/fitsViewer/hooks/useJobEndWatcher';

export interface AnalysisJobResult {
    isAnalyzing: boolean;
    /** Why the last analysis job failed (its own message), or `null`. */
    analysisError: string | null;
    analysisResults: AnalysisResult | null;
    startAnalysis: (
        imageFiles?: string[], filterType?: string, stages?: AnalysisStageName[], stackPath?: string
    ) => Promise<void>;
    /** Stops the running analysis job. The busy state ends when the job reaches cancelled. */
    cancelAnalysisJob: () => Promise<void>;
}

export function useAnalysisJob(
    selectedTarget: string,
    shouldFetch: boolean = true,
    onLog?: (line: string) => void,
    onJobStarted?: (jobId: string) => void,
    onClearLogs?: () => void
): AnalysisJobResult {
    const { activeJobs } = useAstrometrics();
    // A naming job and an analysis run work on the same stack, so the backend allows only one at a time.
    // A naming job counts as busy (the button shows Cancel, which stops it) but is not an analysis run:
    // the end-of-job handling below ignores it, so its end fetches no result and logs no failure.
    const isNamingStars = Boolean(selectedTarget) && activeJobs.some(
        (j) => j.target_id === selectedTarget && j.job_type === 'analysis' && isStackNamingJob(j)
    );
    const [analyzingTargetId, setAnalyzingTargetId] = useState<string | null>(null);
    const [analysisResults, setAnalysisResults] = useState<AnalysisResult | null>(null);
    const [activeAnalysisJobId, setActiveAnalysisJobId] = useState<string | null>(null);
    const [analysisError, setAnalysisError] = useState<string | null>(null);
    /** The job this hook started and is watching to its end. */
    const [watchedJobId, setWatchedJobId] = useState<string | null>(null);

    // useImageProcessing passes onLog/onJobStarted/onClearLogs as fresh inline
    // closures on every render, so callbacks here read the latest version via
    // ref rather than depending on them directly - otherwise effects/callbacks
    // that depend on these would re-run (and e.g. restart the log stream,
    // re-dumping its whole tail) on every unrelated re-render.
    const onLogRef = useRef(onLog);
    const onJobStartedRef = useRef(onJobStarted);
    const onClearLogsRef = useRef(onClearLogs);
    useEffect(() => {
        onLogRef.current = onLog;
        onJobStartedRef.current = onJobStarted;
        onClearLogsRef.current = onClearLogs;
    });

    const selectedTargetRef = useRef(selectedTarget);
    useEffect(() => {
        selectedTargetRef.current = selectedTarget;
    }, [selectedTarget]);

    /** The analysis job whose end was handled last, so that each end is handled once. */
    const finishedJobIdRef = useRef<string | null>(null);

    // Clear state when target changes, then do a one-off check for a result
    // an analysis already completed before this hook mounted (e.g. switching
    // back to a previously-analyzed target). An in-flight job for the new
    // target, if any, is picked up by the activeJobs-driven effect below.
    // The clearing runs only when the target really changes, so a result survives
    // hiding and showing the display. The read below runs again on show, to refresh it.
    useOnValueChange(selectedTarget, () => {
        setAnalysisResults(null);
        setAnalyzingTargetId(null);
        setActiveAnalysisJobId(null);
        setAnalysisError(null);
        setWatchedJobId(null);
    });
    useEffect(() => {
        if (!selectedTarget || !shouldFetch) return;
        let cancelled = false;
        fetchAnalysisResults(selectedTarget).then((results) => {
            if (cancelled || selectedTargetRef.current !== selectedTarget) return;
            if (results && results.status === 'finished') {
                setAnalysisResults(results);
            }
        }).catch(() => { /* Ignore */ });
        return () => { cancelled = true; };
    }, [selectedTarget, shouldFetch]);

    // An analysis of this target that runs, whoever started it, shows as busy.
    useEffect(() => {
        if (!selectedTarget || !shouldFetch) return;
        const activeJob = activeJobs.find((j) => j.target_id === selectedTarget && j.job_type === 'analysis' && !isStackNamingJob(j));
        if (!activeJob) return;
        setAnalyzingTargetId(selectedTarget);
        setActiveAnalysisJobId(activeJob.id);
    }, [selectedTarget, shouldFetch, activeJobs]);

    /** Ends the busy state, and shows the result or why there is none. */
    const finishJob = useCallback((job: ProcessingJob) => {
        if (finishedJobIdRef.current === job.id) return;
        finishedJobIdRef.current = job.id;
        const log = (text: string) => onLogRef.current?.(`[${new Date().toLocaleTimeString()}] ${text}`);
        const leaveBusyState = () => {
            setAnalyzingTargetId(null);
            setActiveAnalysisJobId(null);
        };
        if (job.status !== 'completed') {
            if (job.status === 'failed') {
                const message = job.message || 'Analysis failed';
                setAnalysisError(message);
                log(`ERROR: ${message}`);
            }
            leaveBusyState();
            return;
        }
        // The same work has succeeded, so an older failure no longer counts.
        setAnalysisError(null);
        const target = job.target_id;
        fetchAnalysisResults(target).then((results) => {
            if (selectedTargetRef.current !== target || results?.status !== 'finished') return;
            setAnalysisResults(results);
            // Store this as the latest analyzed target for other views
            localStorage.setItem('latestAnalysisTargetId', target);
            log(`Analysis complete for ${target}.${results.message ? ` ${results.message}` : ''}`);
        }).catch(() => { /* Ignore */ }).finally(() => {
            if (selectedTargetRef.current === target) leaveBusyState();
        });
    }, []);

    useEffect(() => {
        if (!selectedTarget || !shouldFetch) return undefined;
        return onJobEnded((job) => {
            if (job.target_id === selectedTarget && job.job_type === 'analysis' && !isStackNamingJob(job)) finishJob(job);
        });
    }, [selectedTarget, shouldFetch, finishJob]);

    // The job started here may have ended before the app knew its id.
    useJobEndWatcher(watchedJobId, (job) => {
        setWatchedJobId(null);
        finishJob(job);
    });

    // The job log panel follows the job's log itself (see useJobLog), whatever kind of job it is.

    const startAnalysis = async (
        imageFiles?: string[], filterType?: string, stages?: AnalysisStageName[], stackPath?: string
    ) => {
        if (!selectedTarget) return;
        const targetToAnalyze = selectedTarget;
        setAnalyzingTargetId(targetToAnalyze);
        setAnalysisResults(null);
        setAnalysisError(null);
        onClearLogsRef.current?.();

        onLogRef.current?.(`[${new Date().toLocaleTimeString()}] Analysis started for ${targetToAnalyze}...`);

        try {
            const result = await analyzeTarget(targetToAnalyze, imageFiles, filterType, stages, stackPath);
            const jobId: string | undefined = result ? (result as any).job_id : undefined;
            if (jobId) {
                setActiveAnalysisJobId(jobId);
                setWatchedJobId(jobId);
                onJobStartedRef.current?.(jobId);
            }
        } catch (err) {
            setAnalyzingTargetId(null);
            setActiveAnalysisJobId(null);
            onLogRef.current?.(`[${new Date().toLocaleTimeString()}] Analysis failed to start.`);
            reportError(err, 'startAnalysis');
        }
    };

    const cancelAnalysisJob = async () => {
        if (!selectedTarget) return;
        const result = await cancelAnalysis(selectedTarget);
        if (result === null) {
            // The request itself failed: the user asked for this, so say so.
            reportError(new Error('The analysis could not be cancelled.'), 'cancelAnalysisJob');
            return;
        }
        // A job the backend could not stop keeps running: say why and keep showing it.
        if (!result.cancelled) {
            emitToast(result.reason || 'The analysis could not be cancelled.', 'warning', 'cancelAnalysisJob');
        }
    };

    return {
        isAnalyzing: analyzingTargetId === selectedTarget || isNamingStars,
        analysisError,
        analysisResults,
        startAnalysis,
        cancelAnalysisJob
    };
}
