/**
 * @file jobSubtitle.ts
 * @description Builds the subtitle of a Recent Jobs card from what the backend recorded on the job.
 * An analysis job names its steps ("Astrometry + Photometry"). A stacking job names the kind of
 * stack ("Luminance" or "Spectral"), and, when two jobs run in order, its place in that order and
 * what the user must know about it, both in the backend's words. A job with nothing recorded gets
 * no subtitle from here, so the card keeps showing its message.
 */
import { ProcessingJob } from '../../common/types/backendTypes';

/** The words shown for each analysis stage the backend records. */
const STAGE_LABELS: Record<string, string> = {
    astrometry: 'Astrometry',
    photometry: 'Photometry',
    spectroscopy: 'Spectroscopy',
    asteroids: 'Asteroids',
};

/** The words shown for each kind of stack. */
const STACK_KIND_LABELS: Record<string, string> = {
    imaging: 'Luminance',
    spectral: 'Spectral',
};

/** The longest skip reason, in characters, that still fits after a stage name on one line. */
const MAX_SKIP_REASON_LENGTH = 24;

/** The steps the backend records on an analysis job (`inputMetrics.steps`). */
interface RecordedSteps {
    requested?: string[];
    run?: string[];
    skipped?: Record<string, string>;
    finished?: boolean;
}

/**
 * Gives a stage its display name.
 *
 * @param {string} stage - The stage name the backend uses, such as `spectroscopy`.
 * @returns {string} The name shown, such as `Spectroscopy`.
 */
const stageLabel = (stage: string): string => STAGE_LABELS[stage] ?? stage;

/**
 * Writes a skipped stage as `Photometry (skipped: needs astrometry)`. The reason is kept only
 * when its first clause is short enough for one line.
 *
 * @param {string} stage - The skipped stage.
 * @param {string} reason - The reason the backend gave.
 * @returns {string} The stage with its short note.
 */
const skippedLabel = (stage: string, reason: string): string => {
    const shortReason = reason.split(':')[0].trim();
    if (shortReason && shortReason.length <= MAX_SKIP_REASON_LENGTH) {
        return `${stageLabel(stage)} (skipped: ${shortReason})`;
    }
    return `${stageLabel(stage)} (skipped)`;
};

/**
 * Builds the subtitle for an analysis job from its recorded steps.
 *
 * @param {RecordedSteps} steps - The steps recorded on the job.
 * @returns {string | null} The subtitle, or `null` when no stage is named.
 */
const analysisSubtitle = (steps: RecordedSteps): string | null => {
    const requested = steps.requested ?? [];
    const skipped = steps.skipped ?? {};
    if (!steps.finished) {
        return requested.length > 0 ? requested.map(stageLabel).join(' + ') : null;
    }
    const run = steps.run ?? [];
    const skippedChosen = Object.keys(skipped).filter((stage) => requested.includes(stage));
    const text = [
        ...run.map(stageLabel),
        ...skippedChosen.map((stage) => skippedLabel(stage, skipped[stage])),
    ].join(' + ');
    return text || null;
};

/**
 * Builds the subtitle for a Recent Jobs card, or `null` when the card should keep the job's
 * message: a failed job (it shows its error), a job type with nothing recorded, and jobs saved
 * before the steps were recorded.
 *
 * @param {Pick<ProcessingJob, 'jobType' | 'status' | 'inputMetrics'>} job - The job.
 * @returns {string | null} The subtitle, or `null`.
 */
export const jobStepsSubtitle = (
    job: Pick<ProcessingJob, 'job_type' | 'status' | 'input_metrics'>,
): string | null => {
    if (job.status === 'failed') return null;
    const metrics = job.input_metrics ?? {};
    if (job.job_type === 'analysis') {
        const steps = metrics.steps as RecordedSteps | undefined;
        return steps ? analysisSubtitle(steps) : null;
    }
    if (job.job_type === 'stacking') {
        // The app's jobs record `stack_kinds`; jobs saved earlier named it `stackKinds`.
        const kinds = (metrics.stack_kinds as string[] | undefined) ?? (metrics.stackKinds as string[] | undefined) ?? [];
        const labels = kinds.map((kind) => STACK_KIND_LABELS[kind] ?? kind);
        if (labels.length === 0) return null;
        const order = [labels.join(' + '), metrics.order_note as string | undefined].filter(Boolean).join(', ');
        const outcome = metrics.outcome_note as string | undefined;
        return outcome ? `${order}. ${outcome}` : order;
    }
    return null;
};

/**
 * Gives the text a Recent Jobs card shows under a job: the steps or stack kind when the job
 * recorded them, else its message without the closing punctuation (jobs saved before the short
 * messages end with a period).
 *
 * @param {Pick<ProcessingJob, 'jobType' | 'status' | 'inputMetrics' | 'message'>} job - The job.
 * @returns {string | null} The text, or `null` when there is nothing to show.
 */
export const jobCardText = (
    job: Pick<ProcessingJob, 'job_type' | 'status' | 'input_metrics' | 'message'>,
): string | null => {
    const steps = jobStepsSubtitle(job);
    if (steps) return steps;
    const message = (job.message ?? '').replace(/[.…\s]+$/u, '').trim();
    return message || null;
};
