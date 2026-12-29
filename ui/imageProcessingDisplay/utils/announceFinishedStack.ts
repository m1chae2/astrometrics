/**
 * @file announceFinishedStack.ts
 * @description Tells the rest of the app that a stacking job made a new stack. A restack writes the
 * same stack path as before, so a viewer that shows that stack must be told to read it again. This
 * file sends that news once per finished job, whichever part of the screen noticed the end first.
 */
import { fetchJob, STACK_PICTURE_REMADE_EVENT } from '../../common/services/imaging/stackReviewService';
import { fetchTargetFiles } from '../../common/services/targetService';
import type { ProcessingJob } from '../../common/types/backendTypes';
import { emit as emitEvent } from '../../common/utils/eventBus';
import { isJobEnded } from '../../common/fitsViewer/utils/jobStatus';

/** The jobs already announced (or being announced), so a job is never announced twice. */
const announcedJobIds = new Set<string>();

/** Forgets every announced job. Used by tests. */
export function resetAnnouncedStackJobs(): void {
    announcedJobIds.clear();
}

/**
 * Reads the files of a target's stacks from the file list.
 *
 * @param targetId The target.
 * @return The stacked files, or an empty list when they cannot be read.
 */
async function readStackPaths(targetId: string): Promise<string[]> {
    try {
        const files = await fetchTargetFiles(targetId);
        return (files.stacks ?? []).map((stack) => stack.stacked_image).filter(Boolean);
    } catch {
        return [];
    }
}

/**
 * Announces a finished stacking job once. A job that completed makes the library data refresh
 * (`targetsUpdated`) and tells each viewer showing one of the target's stacks to read it again. A job that
 * failed or was cancelled announces nothing. A job that is still running is left for a later call.
 *
 * @param targetId The target the job stacked.
 * @param jobId The job's id.
 * @param knownJob The job as already read, or leave out to read it now.
 */
export async function announceFinishedStack(
    targetId: string,
    jobId: string,
    knownJob?: ProcessingJob | null,
): Promise<void> {
    if (announcedJobIds.has(jobId)) return;
    announcedJobIds.add(jobId);
    let job = knownJob ?? null;
    try {
        if (!job) job = await fetchJob(jobId);
    } catch {
        job = null;
    }
    if (!job || !isJobEnded(job.status)) {
        // Not over yet (or not readable): the next look may announce it.
        announcedJobIds.delete(jobId);
        return;
    }
    if (job.status !== 'completed') return;

    const paths = await readStackPaths(targetId);
    emitEvent('targetsUpdated', { id: targetId });
    for (const stackPath of paths) {
        emitEvent(STACK_PICTURE_REMADE_EVENT, { targetId, stackPath });
    }
}
