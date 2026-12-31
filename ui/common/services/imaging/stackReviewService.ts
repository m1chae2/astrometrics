/**
 * @file stackReviewService.ts
 * @description Calls the backend for the checks a person can run on a finished stack: making the
 * preview picture again, reading why frames were set aside, reading the warnings a stack raised,
 * and asking whether more frames still help it. The slow checks (the preview remake, the stack
 * comparison, the frame check and the stacking gain measurement) start a background job; the
 * answer is the result, or the job to follow.
 */

import { callBackend } from '../backendApi';
import { BackendError } from '../backendError';
import { toProcessingJob } from './jobRecords';
import { GateStatus, SubjectLevel } from '../../types/backendTypes';
import type {
    JobMeasurement,
    PreviewRemakeResult,
    ProcessingJob,
    QualityMeasurement,
    SetAsideFrameTransfer,
    FrameCheck,
    StackReviewStart,
    StackSummary,
    StackingGain,
} from '../../types/backendTypes';

/** The event the image viewer listens for, so it reads a rewritten picture again. */
export const STACK_PICTURE_REMADE_EVENT = 'stackPictureRemade';

/** The imaging stack or the spectral stack of a target. */
export type StackKind = 'imaging' | 'spectral';

/** The choices for one preview run. A choice left out uses the app setting. */
export interface PreviewRemakeOptions {
    /** Turn the Cosmic Clarity denoise on or off for this run. */
    denoise?: boolean;
    /** The denoise strength for this run, from 0 to 1. */
    denoiseStrength?: number;
    /** Turn the star toning on or off for this run. */
    starToning?: boolean;
    /** The stacked file to make the picture of. Left out, the backend takes the newest stack of the kind. */
    stackPath?: string;
}

/**
 * Starts making a target's preview picture again.
 * @param targetId The target.
 * @param kind The imaging or spectral stack.
 * @param options The choices for this one run.
 * @return The result when it finished at once, or the job to follow.
 */
export async function startPreviewRemake(
    targetId: string,
    kind: StackKind,
    options: PreviewRemakeOptions = {}
): Promise<StackReviewStart> {
    // Silent: the panel shows the error beside the button, so no second message pops up.
    return callBackend(
        'processing:remake_preview',
        {
            target_id: targetId,
            kind,
            denoise: options.denoise,
            denoise_strength: options.denoiseStrength,
            star_toning: options.starToning,
            stack_path: options.stackPath,
        },
        { silent: true }
    );
}

/**
 * Reads the saved summary of one stack of a target: how it was made, its path and the job that
 * made it. A stack with no saved summary is a normal case.
 * @param targetId The target.
 * @param stackPath The file of the stack.
 * @return The summary, or `null` when the target has no such stack or the stack has no summary.
 */
export async function fetchStackSummary(targetId: string, stackPath: string): Promise<StackSummary | null> {
    try {
        return await callBackend(
            'processing:stack_summary', { target: targetId, stack_path: stackPath }, { silent: true });
    } catch (error) {
        if (error instanceof BackendError && error.code === 'not_found') return null;
        throw error;
    }
}

/**
 * Reads one background job's whole record (`jobs:query` with `detail: 'full'`).
 * @param jobId The job's id.
 * @return The job, or `null` if the backend has no such job.
 */
export async function fetchJob(jobId: string): Promise<ProcessingJob | null> {
    try {
        const answer = await callBackend('jobs:query', { job_id: jobId, detail: 'full' }, { silent: true });
        return answer?.job ? toProcessingJob(answer.job) : null;
    } catch (error) {
        if (error instanceof BackendError && error.code === 'not_found') return null;
        throw error;
    }
}

/**
 * Lists the frames set aside for a target, with the reason on record for each.
 * @param targetId The target.
 * @return One record per frame in the target's `_excluded` folders.
 */
export async function fetchSetAsideFrames(targetId: string): Promise<SetAsideFrameTransfer[]> {
    return callBackend('quality:set_aside_frames', { target: targetId }, { silent: true });
}

/** One warning of a stack, in the fields the Stack Summary shows. */
export interface StackWarning {
    /** The registered metric name, such as `stacking.gate_flat_noise`. */
    metric: string;
    /** The number that was checked, or `null` when the check has no number. */
    value: number | null;
    /** The limit the number was checked against, or `null` when it has none. */
    limit: number | null;
    /** The unit of the value and the limit; empty when it has none. */
    unit: string;
    /** One sentence from the check. */
    reason: string;
    /** What the stacking step did about it, when it acted. */
    action_taken: string | null;
    /** The register entry ID behind the limit. */
    register_entry: string | null;
}

/**
 * Turns a warning of a job into the fields the panel shows.
 * @param warning The failed check, as `jobs:query` sends it.
 * @return The same warning in panel form.
 */
const stackWarningFromJob = (warning: JobMeasurement): StackWarning => ({
    metric: warning.name,
    value: warning.value ?? null,
    limit: warning.limit ?? null,
    unit: warning.unit ?? '',
    reason: warning.reason ?? '',
    action_taken: warning.action_taken ?? null,
    register_entry: warning.register_entry ?? null,
});

/**
 * Turns a stored measurement row with a failed check into the fields the panel shows.
 * @param row The row, as `quality:query` sends it.
 * @return The row in panel form.
 */
const stackWarningFromRow = (row: QualityMeasurement): StackWarning => ({
    metric: row.metric,
    value: row.value ?? null,
    limit: row.check_limit?.value ?? null,
    unit: row.check_limit?.unit ?? row.unit ?? '',
    reason: row.reason ?? '',
    action_taken: row.action_taken ?? null,
    register_entry: row.check_limit?.register_entry ?? null,
});

/**
 * Lists the warnings a stacking job detected.
 * @param jobId The id of the stacking job that made the stack.
 * @return One warning for each failed check of the job; empty when there are none, or when the
 *     job is no longer on record. A missing job is an answer, not a failure, so the caller does
 *     not ask again and falls back to the checks stored for the stack.
 */
export async function fetchStackJobWarnings(jobId: string): Promise<StackWarning[]> {
    try {
        const answer = await callBackend(
            'jobs:query', { job_id: jobId, detail: 'warnings' }, { silent: true });
        return (answer.warnings ?? []).map(stackWarningFromJob);
    } catch (error) {
        if (error instanceof BackendError && error.code === 'not_found') return [];
        throw error;
    }
}

/**
 * Lists the failed checks stored for one stack, found by its target and file name. This is for a
 * stack that has no job id (older data), so its warnings are still shown.
 * @param targetId The target.
 * @param stackPath The stack file's path; only its file name is used.
 * @return One warning for each check of that stack whose newest stored result failed.
 */
export async function fetchStoredStackWarnings(
    targetId: string, stackPath: string | null | undefined
): Promise<StackWarning[]> {
    if (!stackPath) return [];
    const fileName = stackPath.split(/[\\/]/).pop() ?? stackPath;
    const rows = await callBackend(
        'quality:query',
        { target_id: targetId, level: SubjectLevel.STACK },
        { silent: true }
    );
    return (rows ?? [])
        .filter((row) => row.subject.subject_id === `${targetId}/${fileName}` && row.check_outcome === GateStatus.FAILED)
        .map(stackWarningFromRow);
}

/**
 * Reads the preview remake result out of a finished job.
 * @param job The job.
 * @return The result the job stored, or `null` if it has none.
 */
export function previewRemakeResultOf(job: ProcessingJob): PreviewRemakeResult | null {
    const stored = job.output_metrics?.result;
    return stored ? (stored as PreviewRemakeResult) : null;
}

/** One stack's measurements, as the backend sends them inside a job result (snake_case keys). */
export interface StackMeasurementsView {
    path: string;
    sky_level?: number | null;
    normalized_noise?: number | null;
    normalized_noise_uncertainty?: number | null;
    not_measured?: Record<string, string>;
    notes?: string[];
}

/** The comparison of two stacks, as the backend sends it inside a job result. */
export interface StackComparisonView {
    before: StackMeasurementsView;
    after: StackMeasurementsView;
    /** One plain sentence for each number. The comparison does not pick a winner. */
    summary: string[];
}

/** The stack report, as the backend sends it inside a job result. */
export interface StackComparisonReportView {
    stack_path: string;
    comparison?: StackComparisonView | null;
    notes?: string[];
}

/**
 * Starts comparing one stack of a target with the one before it.
 * @param targetId The target.
 * @param stackPath The file of the stack.
 * @return The report when it finished at once, or the job to follow.
 */
export async function startStackComparison(targetId: string, stackPath: string): Promise<StackReviewStart> {
    return callBackend('quality:measure_stack', { target_id: targetId, stack_path: stackPath }, { silent: true });
}

/**
 * Reads the stack comparison report out of a finished job.
 * @param job The job.
 * @return The report the job stored, or `null` if it has none.
 */
export function stackComparisonReportOf(job: ProcessingJob): StackComparisonReportView | null {
    const stored = job.output_metrics?.result;
    return stored ? (stored as StackComparisonReportView) : null;
}

/**
 * Starts checking what stacking would do with some frames. Nothing is stacked or changed.
 * @param targetId The target.
 * @param imageFiles The frames the Stack Frames click would send, as file paths.
 * @return The prediction when it finished at once, or the job to follow.
 */
export async function startStackCheck(targetId: string, imageFiles: string[]): Promise<StackReviewStart> {
    // Silent: the panel shows the error beside the button, so no second message pops up.
    return callBackend(
        'processing:check_stack', { target_id: targetId, image_files: imageFiles }, { silent: true });
}

/**
 * Reads the stack prediction out of a finished job.
 * @param job The job.
 * @return The prediction the job stored, or `null` if it has none.
 */
export function stackPredictionOf(job: ProcessingJob): FrameCheck | null {
    const stored = job.output_metrics?.result;
    return stored ? (stored as FrameCheck) : null;
}

/**
 * Reads whether more frames still help one stack: the sentence and the chart, from stored numbers.
 * @param targetId The target.
 * @param stackPath The file of the stack.
 * @return The answer. A stack that shows nothing has an empty sentence and no chart.
 */
export async function fetchStackingGain(targetId: string, stackPath: string): Promise<StackingGain> {
    return callBackend('processing:stacking_gain', { target_id: targetId, stack_path: stackPath }, { silent: true });
}

/**
 * Starts measuring, from the frames of one stack, how much clearer faint stars get as frames are added.
 * @param targetId The target.
 * @param stackPath The file of the stack.
 * @return The job to follow, or the result when it finished at once.
 */
export async function startStackingGainMeasurement(targetId: string, stackPath: string): Promise<StackReviewStart> {
    // Silent: the panel shows the error beside the button, so no second message pops up.
    return callBackend(
        'processing:measure_stacking_gain', { target_id: targetId, stack_path: stackPath }, { silent: true });
}
