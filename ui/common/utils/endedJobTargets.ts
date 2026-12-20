/**
 * @file endedJobTargets.ts
 * @description Finds which running jobs have ended between two job lists, so the app can tell
 * the screens that the jobs' targets changed.
 */

import type { ProcessingJobPulse } from '../types/backendTypes';

/**
 * Lists the targets of the jobs that were running before and are gone now.
 *
 * The backend sends only the running jobs, so a job that is missing from the new list has
 * ended (finished, failed or been cancelled), whichever program started it.
 * @param previousJobs The running jobs the last time the list changed.
 * @param currentJobs The running jobs now.
 * @return Each target with an ended job, once, in the order the jobs were listed.
 */
export function endedJobTargets(
  previousJobs: readonly ProcessingJobPulse[],
  currentJobs: readonly ProcessingJobPulse[]
): string[] {
  const currentIds = new Set(currentJobs.map((job) => job.job_id));
  const targets: string[] = [];
  for (const job of previousJobs) {
    if (currentIds.has(job.job_id) || !job.target_id || targets.includes(job.target_id)) continue;
    targets.push(job.target_id);
  }
  return targets;
}
