/**
 * Service for managing image processing, log tailing, and variability analysis actions via the JSON-RPC backend api.
 */

import { callBackend, CancelAnalysisResult, CancelProcessingResult } from '../backendApi';
import { ProcessStatus, AnalysisResult, ProcessingJob } from '../../types/backendTypes';
import { formatJobLogLine, toProcessingJob, type JobKind } from './jobRecords';

/**
 * Initiates image processing (stacking) for a target.
 */
export async function processTarget(
    objectId: string,
    imageFiles?: string[],
    logFile?: string
): Promise<ProcessStatus | null> {
    try {
        const result = await callBackend('processing:stack', {
            target_id: objectId,
            image_files: imageFiles,
            log_file: logFile
        });
        return result as ProcessStatus;
    } catch {
        return null;
    }
}

/** Most unfinished jobs one `jobs:query` call lists for the active-jobs feed. */
const ACTIVE_JOBS_LIMIT = 50;

/** How many jobs a job list asks for when the caller names no limit. */
const DEFAULT_JOBS_LIMIT = 50;

/**
 * Fetches the jobs running now anywhere in the app, with their progress.
 *
 * Reads the job history (`jobs:query` with `active_only`). A job left at
 * "started" or "running" by a program that stopped is not listed: the
 * history marks it as stale after an hour without an update.
 */
export async function fetchAllProcesses(): Promise<(ProcessingJob & JobKind)[]> {
    try {
        const answer = await callBackend('jobs:query', { active_only: true, limit: ACTIVE_JOBS_LIMIT });
        return (answer?.jobs ?? []).filter((job) => job.is_active).map(toProcessingJob);
    } catch {
        return [];
    }
}

/**
 * Checks if a processing job is active for a target.
 */
export async function isProcessing(objectId: string): Promise<boolean> {
    try {
        const result = await callBackend('processing:status', { target_id: objectId });
        return result?.processing ?? false;
    } catch {
        return false;
    }
}

/**
 * Requests cancellation of a processing job.
 * @return The answer, whose `message` says why a job was not stopped (for example,
 *   it runs in another program), or null if the request failed.
 */
export async function cancelProcessing(
    objectId: string
): Promise<CancelProcessingResult | null> {
    try {
        const result = await callBackend('processing:cancel', { target_id: objectId });
        return result as CancelProcessingResult;
    } catch {
        return null;
    }
}

/**
 * Requests cancellation of the analysis job of a target.
 * @return The answer, whose `reason` says why no job was stopped (for example, it runs in
 *   another program or none is running), or null if the request failed.
 */
export async function cancelAnalysis(
    objectId: string
): Promise<CancelAnalysisResult | null> {
    try {
        const result = await callBackend('analysis:cancel', { target_id: objectId });
        return result as CancelAnalysisResult;
    } catch {
        return null;
    }
}

/** The analysis stages a caller can ask the backend to run by name. */
export type AnalysisStageName = 'astrometry' | 'photometry' | 'spectroscopy' | 'spectral_variation';

/**
 * Initiates scientific image analysis (astrometry, photometry, or spectroscopy) for a target.
 *
 * @param objectId The target to analyze.
 * @param imageFiles The files chosen in the UI. The backend uses a target's stack when it has one.
 * @param filterType The filter name to tell the backend, if known.
 * @param type The analysis type, used when no stages are named.
 * @param stages The stages to run, a non-empty subset of astrometry, photometry, spectroscopy and spectral variation.
 *   Leave it out to let the backend choose from the file type. Photometry and spectroscopy never
 *   run astrometry: without a solved stack the backend skips them and says why.
 * @param stackPath The stacked file the run is for (the stack on screen). Left out, the backend takes the
 *   newest stack of each stage's kind.
 * @returns The started job, or null if the request failed.
 */
export async function analyzeImage(
    objectId: string,
    imageFiles?: string[],
    filterType?: string,
    type: string = 'photometry',
    stages?: AnalysisStageName[],
    stackPath?: string
): Promise<AnalysisResult | null> {
    try {
        const result = await callBackend('analysis:analyze_image', {
            target_id: objectId,
            image_files: imageFiles,
            filter_name: filterType,
            type: type,
            ...(stages && stages.length > 0 ? { stages } : {}),
            ...(stackPath ? { stack_path: stackPath } : {})
        });
        return result || null;
    } catch {
        return null;
    }
}

export const analyzeTarget = (
    objectId: string,
    imageFiles?: string[],
    filterType?: string,
    stages?: AnalysisStageName[],
    stackPath?: string
) => analyzeImage(objectId, imageFiles, filterType, 'photometry', stages, stackPath);


/**
 * Fetches the results of variability analysis.
 */
export async function fetchAnalysisResults(
    objectId: string
): Promise<AnalysisResult | null> {
    try {
        const result = await callBackend('analysis:get_results', { target_id: objectId });
        return result as AnalysisResult;
    } catch {
        return null;
    }
}


// useStackingJob fires two independent effects that both call fetchJobs() for
// the same target as soon as it's selected (job-history load + process-status
// check); coalesce same-target/jobType calls into one shared in-flight request.
const inFlightJobsRequests = new Map<string, Promise<ProcessingJob[]>>();

/**
 * Fetches whole job records from the job history (`jobs:query` with `detail: 'full'`),
 * newest first, optionally filtered by target and job type.
 *
 * Concurrent calls with the same targetId/jobType are coalesced into a single
 * shared in-flight request rather than issuing duplicate backend calls — e.g.
 * useStackingJob fires two independent effects that both call fetchJobs() for
 * the same target as soon as it's selected.
 *
 * @param {string} [targetId] - Restricts results to jobs for this target, if provided.
 * @param {string} [jobType] - Restricts results to jobs of this type, if provided.
 * @param {{before?: string, limit?: number}} [paging] - Optional paging. `before` is a local
 *   ISO time: only jobs created earlier than it come back. `limit` is how many jobs to ask for,
 *   from 1 to 500 (50 when left out).
 * @returns {Promise<ProcessingJob[]>} The matching processing jobs.
 */
export function fetchJobs(
    targetId?: string,
    jobType?: string,
    paging?: { before?: string; limit?: number }
): Promise<ProcessingJob[]> {
    const key = `${targetId ?? ''}::${jobType ?? ''}::${paging?.before ?? ''}::${paging?.limit ?? ''}`;
    const inFlight = inFlightJobsRequests.get(key);
    if (inFlight) return inFlight;

    const request = (async () => {
        try {
            const answer = await callBackend('jobs:query', {
                target_id: targetId,
                job_type: jobType,
                detail: 'full',
                limit: paging?.limit ?? DEFAULT_JOBS_LIMIT,
                ...(paging?.before ? { before: paging.before } : {}),
            });
            return (answer?.jobs ?? []).map(toProcessingJob);
        } catch {
            return [];
        }
    })().finally(() => {
        inFlightJobsRequests.delete(key);
    });

    inFlightJobsRequests.set(key, request);
    return request;
}

/**
 * Fetches the last log lines of one job, whole (`jobs:query` with `detail: 'log_tail'`).
 * @param jobId The job.
 * @param lines How many of the last lines to read, from 1 to 100,000.
 * @return The lines as `<time> - <level> - <message>`, oldest first; empty when the job is
 *   unknown or the read fails.
 */
export async function fetchJobLogTail(jobId: string, lines: number = 100): Promise<string[]> {
    try {
        // Silent: a job that is not recorded yet has no log, which is not an error to show.
        const answer = await callBackend(
            'jobs:query',
            { job_id: jobId, detail: 'log_tail', lines, max_line_chars: null },
            { silent: true }
        );
        return (answer?.log_lines ?? []).map(formatJobLogLine);
    } catch {
        return [];
    }
}

/**
 * Streams the tail of logs for a specific job ID by polling the job's log in the
 * job history, which is scoped strictly to this job_id and cannot be
 * cross-contaminated by unrelated logging elsewhere in the process.
 */
export async function streamJobLog(
    jobId: string,
    onChunk: (line: string) => void
): Promise<() => void> {
    let cancelled = false;
    let lastSeenLine = '';

    const poll = async () => {
        if (cancelled) return;
        let isTerminal = false;
        try {
            const lines = await fetchJobLogTail(jobId, 2000);
            if (!cancelled && lines.length > 0) {
                if (!lastSeenLine) {
                    for (const line of lines) {
                        onChunk(line);
                        if (
                            line.includes('analysis complete') ||
                            line.includes('Analysis complete') ||
                            line.includes('Stacking complete') ||
                            line.includes('status: success stack') ||
                            line.includes('FATAL ERROR')
                        ) {
                            isTerminal = true;
                        }
                    }
                    lastSeenLine = lines[lines.length - 1];
                } else {
                    const idx = lines.lastIndexOf(lastSeenLine);
                    const newLines = idx !== -1 ? lines.slice(idx + 1) : lines;
                    for (const line of newLines) {
                        onChunk(line);
                        if (
                            line.includes('analysis complete') ||
                            line.includes('Analysis complete') ||
                            line.includes('Stacking complete') ||
                            line.includes('status: success stack') ||
                            line.includes('FATAL ERROR')
                        ) {
                            isTerminal = true;
                        }
                    }
                    if (lines.length > 0) {
                        lastSeenLine = lines[lines.length - 1];
                    }
                }
            }
        } catch {
            // Silently ignore log fetch failure during transient state
        }
        if (!cancelled && !isTerminal) {
            setTimeout(poll, 1500);
        }
    };

    poll();

    return (): void => {
        cancelled = true;
    };
}

/**
 * Requests the backend to launch the Siril GUI for a specific target.
 * @param targetId The unique identifier of the target.
 * @return True if the request was successfully sent.
 */
export async function openSiril(targetId: string): Promise<boolean> {
    try {
        const result = await callBackend('processing:siril_open', { target_id: targetId });
        return !!result;
    } catch {
        return false;
    }
}
