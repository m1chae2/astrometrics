/**
 * @file jobRecords.ts
 * @description Turns the answers of the job history read (`jobs:query`) into the forms the app
 * shows: a job record with its progress as two numbers, and a log line as one line of text.
 */

import type { JobLogLine, JobSummary, ProcessingJob } from '../../types/backendTypes';

/** What `jobs:query` adds to each job. An older backend sends only `kind`. */
export interface JobKind {
    /** `"stack_naming"` for a stack's star-naming job, else `null`. */
    kind?: string | null;
    /** The word for the job's kind, such as "Download". */
    label?: string;
    /** `false` for a job that no job list shows: a test run, or a download the app started by itself. */
    is_listed?: boolean;
}

/**
 * Says whether a job list shows a job. The backend decides; without its word, every job shows.
 * @param job A job record.
 * @return `true` unless the backend left it out of the lists.
 */
export function isListedJob(job: JobKind): boolean {
    return job.is_listed !== false;
}

/**
 * Turns one job from the job history read into the app's job record.
 * @param job A job as `jobs:query` lists it. With `detail: 'full'` it also carries the stored
 *   input and output numbers and the log file.
 * @return The same job in the app's record form.
 */
export function toProcessingJob(job: JobSummary & JobKind): ProcessingJob & JobKind {
    return {
        id: job.id,
        target_id: job.target_id ?? '',
        job_type: job.job_type,
        status: job.status,
        progress_current: job.progress_done,
        progress_total: job.progress_total,
        message: job.message ?? null,
        log_file_path: job.log_file_path ?? null,
        created_at: job.created_at ?? null,
        updated_at: job.updated_at ?? null,
        completed_at: job.completed_at ?? null,
        input_metrics: job.input_metrics ?? null,
        output_metrics: job.output_metrics ?? null,
        kind: job.kind ?? null,
        label: job.label,
        is_listed: job.is_listed,
    };
}

/** The `kind` the backend gives a stack's star-naming job. */
const STACK_NAMING_KIND = 'stack_naming';

/**
 * Says whether a job is a stack's star-naming job. The backend records it as an `analysis` job,
 * but it is not an Analyze Target run: it has no analysis result, and the stack view follows it.
 * @param job A job record, as `toProcessingJob` makes it.
 * @return `true` when the backend labeled the job `stack_naming`.
 */
export function isStackNamingJob(job: JobKind): boolean {
    return job.kind === STACK_NAMING_KIND;
}

/**
 * Turns one line of a job log into the text the log viewer shows.
 * @param line A log line as `jobs:query` sends it.
 * @return The line as `<time> - <level> - <message>`.
 */
export function formatJobLogLine(line: JobLogLine): string {
    return `${line.time} - ${line.level} - ${line.text}`;
}
