/**
 * @file stackReviewService.ts
 * @description Calls the backend for the checks a person can run on a finished stack: making the
 * preview picture again, reading a stack's summary with its warnings, and reading the signal and exposure chart of a stack. The slow checks (the preview
 * remake, the stack comparison and the frame check) start a background job; the answer is the
 * result, or the job to follow.
 */

import { callBackend } from '../backendApi';
import { BackendError } from '../backendError';
import { toProcessingJob } from './jobRecords';
import type {
    PreviewRemakeResult,
    ProcessingJob,
    FrameCheck,
    StackReviewStart,
    StackSummaryAnswer,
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
export async function fetchStackSummary(targetId: string, stackPath: string): Promise<StackSummaryAnswer | null> {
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
 * Reads the signal and exposure chart of one stack, from stored numbers.
 * @param targetId The target.
 * @param stackPath The file of the stack.
 * @return The chart, or why there is none. A stack that shows nothing has neither.
 */
export async function fetchStackingGain(targetId: string, stackPath: string): Promise<StackingGain> {
    return callBackend('processing:stacking_gain', { target_id: targetId, stack_path: stackPath }, { silent: true });
}
