/**
 * @fileoverview Tests for the header line of a stack's own star names: the job's progress while it
 * runs, the count line "N named stars, M with photometry" and notes when it is done, the plate-solution
 * status, and why a naming failed.
 */
import { describe, expect, it } from 'vitest';
import {
  describeStackIdentification, describeStarCounts, hasNoPlateSolution, NO_PLATE_SOLUTION_TEXT,
} from '../hooks/useStackIdentification';

const base = { running: false, jobId: 'j1', progress: null, message: null, error: null, identification: null };

describe('describeStackIdentification', () => {
  it('shows the progress while the job runs', () => {
    expect(describeStackIdentification({ ...base, running: true, progress: 0.42, message: 'Downloading Gaia sky tiles' }))
      .toBe("Naming the stack's stars 42% - Downloading Gaia sky tiles");
  });

  it('gives the count line and the notes when done', () => {
    const identification = {
      stars: [{ id: 'HD 1', name: 'Vega', x: 1, y: 2, referenceWidth: 10, referenceHeight: 10 }],
      namedCount: 1200, photometryCount: 48,
      notes: ['Offline: the names come from Gaia only, because SIMBAD cannot be asked.'],
    };
    expect(describeStackIdentification({ ...base, identification })).toBe(
      '1,200 named stars, 48 with photometry. '
      + 'Offline: the names come from Gaia only, because SIMBAD cannot be asked.'
    );
  });

  it('says why the job failed, and nothing before the first answer', () => {
    expect(describeStackIdentification({ ...base, error: 'disk full' })).toBe('Naming the stars failed: disk full');
    expect(describeStackIdentification(undefined)).toBeNull();
  });

  it('shows a stack with no plate solution as a status', () => {
    const state = { ...base, error: 'The stack has no plate solution' };
    expect(hasNoPlateSolution(state)).toBe(true);
    expect(describeStackIdentification(state)).toBe(NO_PLATE_SOLUTION_TEXT);
    expect(hasNoPlateSolution({ ...base, error: 'disk full' })).toBe(false);
  });

  it('reads the no-plate-solution flag the backend sends, before any error text', () => {
    const identification = { stars: [], namedCount: 0, photometryCount: 0, noPlateSolution: true };
    const state = { ...base, identification };
    expect(hasNoPlateSolution(state)).toBe(true);
    expect(describeStackIdentification(state)).toBe(NO_PLATE_SOLUTION_TEXT);
    expect(hasNoPlateSolution({ ...state, identification: { ...identification, noPlateSolution: false } })).toBe(false);
    expect(hasNoPlateSolution({ ...state, running: true })).toBe(false);
  });
});

describe('describeStarCounts', () => {
  it('writes the count line with thousands separators and a singular for one star', () => {
    expect(describeStarCounts(312, 48)).toBe('312 named stars, 48 with photometry');
    expect(describeStarCounts(12345, 0)).toBe('12,345 named stars, 0 with photometry');
    expect(describeStarCounts(1, 1)).toBe('1 named star, 1 with photometry');
  });
});
