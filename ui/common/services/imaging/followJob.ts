/**
 * @file followJob.ts
 * @description Follows one background job to its end. The backend sends one `job:ended` message for each job
 * that ends, whichever program ran it, and the app passes it on as the `jobEnded` app event. The job is also
 * read once at the start and once after the connection was lost, because it may have ended before anyone
 * listened. Nothing else in the app finds out that a job is over.
 */
import type { JobSummary, ProcessingJob } from '../../types/backendTypes';
import { emit, on } from '../../utils/eventBus';
import { isJobEnded } from '../../fitsViewer/utils/jobStatus';
import { socketClient } from '../../utils/socketClient';
import { toProcessingJob, type JobKind } from './jobRecords';
import { fetchJob } from './stackReviewService';

/** The app event that a job ended. Its payload is the job's record. */
const JOB_ENDED = 'jobEnded';

/**
 * Which job to follow: its id, or a function that finds the job (for a job that has no id yet).
 * A finder may return `null` or `undefined` while the job cannot be found.
 */
export type JobLookup = string | (() => Promise<ProcessingJob | null | undefined>);

/**
 * Passes the backend's `job:ended` message on to the parts of the app that wait for a job.
 * @param job The job's full record, as the backend sends it.
 */
export function announceJobEnded(job: JobSummary & JobKind): void {
    emit(JOB_ENDED, toProcessingJob(job));
}

/**
 * Calls a function for every job that ends.
 * @param handler Called with the job's record.
 * @return A function that stops the calls.
 */
export function onJobEnded(handler: (job: ProcessingJob & JobKind) => void): () => void {
    return on(JOB_ENDED, (job) => handler(job as ProcessingJob & JobKind));
}

/**
 * Calls a function once when a job has completed, failed or been cancelled.
 * @param lookup The job.
 * @param onEnded Called with the ended job.
 * @return A function that stops following it.
 */
export function followJob(lookup: JobLookup, onEnded: (job: ProcessingJob) => void): () => void {
    let isOver = false;
    const detachers: (() => void)[] = [];
    const stop = () => {
        isOver = true;
        for (const detach of detachers) detach();
    };
    const finish = (job: ProcessingJob | null | undefined) => {
        if (isOver || !job || !isJobEnded(job.status)) return;
        stop();
        onEnded(job);
    };
    const look = async () => {
        try {
            finish(typeof lookup === 'string' ? await fetchJob(lookup) : await lookup());
        } catch {
            // The message, or the next connection, tells.
        }
    };
    detachers.push(onJobEnded((job) => {
        if (typeof lookup !== 'string') void look();
        else if (job.id === lookup) finish(job);
    }));
    const onConnected = () => { void look(); };
    socketClient.on('connected', onConnected);
    detachers.push(() => socketClient.off('connected', onConnected));
    void look();
    return stop;
}
