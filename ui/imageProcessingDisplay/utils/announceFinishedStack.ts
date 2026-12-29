/**
 * @file announceFinishedStack.ts
 * @description Tells the rest of the app that a stacking job made a new stack. A restack writes the
 * same stack path as before, so a viewer that shows that stack must be told to read it again.
 */
import { STACK_PICTURE_REMADE_EVENT } from '../../common/services/imaging/stackReviewService';
import { fetchTargetFiles } from '../../common/services/targetService';
import type { ProcessingJob } from '../../common/types/backendTypes';
import { emit as emitEvent } from '../../common/utils/eventBus';

/**
 * Tells each viewer that shows one of the target's stacks to read it again.
 *
 * @param job The ended stacking job. One that failed or was cancelled made no stack, so it tells nothing.
 */
export async function announceFinishedStack(job: ProcessingJob): Promise<void> {
    if (job.status !== 'completed') return;
    let paths: string[] = [];
    try {
        const files = await fetchTargetFiles(job.target_id);
        paths = (files.stacks ?? []).map((stack) => stack.stacked_image).filter(Boolean);
    } catch {
        // The files cannot be read now; the views read them when they are shown again.
    }
    for (const stackPath of paths) {
        emitEvent(STACK_PICTURE_REMADE_EVENT, { targetId: job.target_id, stackPath });
    }
}
