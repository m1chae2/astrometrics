/**
 * @file test_endedJobTargets.test.ts
 * @description Checks that `endedJobTargets` names the targets of jobs that left the running list.
 */

import { describe, expect, it } from 'vitest';
import { endedJobTargets } from '../utils/endedJobTargets';

/** Builds a running-job entry. */
const job = (jobId: string, targetId: string) => ({ job_id: jobId, target_id: targetId, status: 'running' });

describe('endedJobTargets', () => {
  it('names the target of a job that is no longer running', () => {
    expect(endedJobTargets([job('a', 'M 57'), job('b', 'M 81')], [job('b', 'M 81')])).toEqual(['M 57']);
  });

  it('names nothing while every job still runs or a job just started', () => {
    expect(endedJobTargets([job('a', 'M 57')], [job('a', 'M 57'), job('b', 'M 81')])).toEqual([]);
  });

  it('names a target once when two of its jobs ended', () => {
    expect(endedJobTargets([job('a', 'M 57'), job('b', 'M 57')], [])).toEqual(['M 57']);
  });
});
