/**
 * Service for managing image processing, log tailing, and variability analysis actions via the JSON-RPC backend api.
 */

import { callBackend, CancelAnalysisResult, CancelProcessingResult } from '../backendApi';
import { AnalysisStart, ProcessStatus, AnalysisResult, ProcessingJob } from '../../types/backendTypes';
import { formatJobLogLine, toProcessingJob, type JobKind } from './jobRecords';

/**
 * Initiates image processing (stacking) for a target.
 */
export async function processTarget(
    objectId: string,
    imageFiles?: string[]
): Promise<ProcessStatus | null> {
    try {
        const result = await callBackend('processing:stack', {
            target_id: objectId,
            image_files: imageFiles
        });
        return result as ProcessStatus;
    } catch {
        return null;
    }
}

/** How many jobs a job list asks for when the caller names no limit. */
const DEFAULT_JOBS_LIMIT = 50;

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
 * Requests cancellation of a target's processing jobs.
 * @param objectId The target.
 * @param jobId Cancel only this job. Left out, every processing job of the target.
 * @return The answer, whose `message` says why a job was not stopped (for example,
 *   it runs in another program), or null if the request failed.
 */
export async function cancelProcessing(
    objectId: string,
    jobId?: string
): Promise<CancelProcessingResult | null> {
    try {
        const result = await callBackend(
            'processing:cancel', jobId ? { target_id: objectId, job_id: jobId } : { target_id: objectId });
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
export type AnalysisStageName = 'astrometry' | 'photometry' | 'spectroscopy';

/**
 * Initiates scientific image analysis (astrometry, photometry, or spectroscopy) for a target.
 *
 * @param objectId The target to analyze.
 * @param imageFiles The files chosen in the UI. The backend uses a target's stack when it has one.
 * @param filterType The filter name to tell the backend, if known.
 * @param type The analysis type, used when no stages are named.
 * @param stages The stages to run, a non-empty subset of astrometry, photometry and spectroscopy.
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
): Promise<AnalysisStart | null> {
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

/** How often the log of a running job is read again, in milliseconds. */
const LOG_READ_INTERVAL_MS = 1500;

/**
 * Follows the log of a running job until the caller stops it.
 * @param jobId The job.
 * @param onChunk Called with each new line, oldest first.
 * @return A function that stops reading.
 */
export async function streamJobLog(
    jobId: string,
    onChunk: (line: string) => void
): Promise<() => void> {
    let cancelled = false;
    let lastSeenLine: string | null = null;

    const read = async () => {
        const lines = await fetchJobLogTail(jobId, 2000);
        if (cancelled) return;
        // -1 when no line was seen yet, or when the last one is no longer in the tail.
        const seen = lastSeenLine === null ? -1 : lines.lastIndexOf(lastSeenLine);
        for (const line of lines.slice(seen + 1)) onChunk(line);
        if (lines.length > 0) lastSeenLine = lines[lines.length - 1];
        setTimeout(() => { if (!cancelled) void read(); }, LOG_READ_INTERVAL_MS);
    };

    void read();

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
