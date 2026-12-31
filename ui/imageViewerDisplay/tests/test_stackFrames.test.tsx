/**
 * @file test_stackFrames.test.tsx
 * @description Checks that the Information panel's Frames and Exposure Time describe the same
 * pictures: those in the shown stack, not every picture in the library.
 */

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

const targetMock = vi.fn();
const headerMock = vi.fn();
const summaryMock = vi.fn();
vi.mock('../../common/services/targetService', () => ({
  fetchTargetObject: (...args: unknown[]) => targetMock(...args),
  fetchTargetFiles: vi.fn(async () => ({ files: [] })),
  fetchTargetFrameHeader: (...args: unknown[]) => headerMock(...args),
  sendTargetToPhone: vi.fn(),
}));
vi.mock('../../common/services/imaging/stackReviewService', () => ({
  fetchStackSummary: (...args: unknown[]) => summaryMock(...args),
}));

import { TargetDetailsManager } from '../targetDetailsManager/TargetDetailsManager';

/** Makes so many pictures of one exposure time. */
const pictures = (count: number, exposure_s: number) => Array.from({ length: count }, () => ({ filter: 'L', exposure_s }));

/** The library holds more pictures than either stack. */
const target = {
  id: 'NGC 2403',
  frames: [...pictures(35, 300), ...pictures(14, 60), ...pictures(1, 30)],
  stacks: [
    { stacked_image: '/stacks/new.fits', filter: 'L', frames_stacked: 20, created_at: '2026-12-30T00:00:00Z' },
    { stacked_image: '/stacks/old.fits', filter: 'L', frames_stacked: 14, created_at: '2026-02-01T00:00:00Z' },
  ],
};

/** Gives one exposure group of a stack summary. */
const group = (exposure_s: number, frames_stacked: number) => ({ exposure_s, frames_stacked, left_out_reason: null });

describe('Frames of the shown stack', () => {
  beforeEach(() => {
    targetMock.mockReset().mockResolvedValue(target);
    headerMock.mockReset().mockResolvedValue([{ key: 'EXPTIME', value: '6000' }]);
    summaryMock.mockReset().mockImplementation(async (_target: string, path: string) => (
      { exposure_groups: path === '/stacks/new.fits' ? [group(300, 20)] : [group(60, 14)] }
    ));
  });
  afterEach(cleanup);

  /** Without a chosen picture, the newest stack's frames are listed. */
  it('lists the frames of the newest stack, matching its exposure time', async () => {
    render(<TargetDetailsManager selectedTarget="NGC 2403" />);
    expect(await screen.findByText('20 × 300″')).toBeTruthy();
    expect(await screen.findByText('1 h 40 min')).toBeTruthy();
    expect(screen.queryByText('35 × 300″')).toBeNull();
    expect(screen.queryByText('14 × 60″')).toBeNull();
    expect(summaryMock).toHaveBeenCalledWith('NGC 2403', '/stacks/new.fits');
  });

  /** The stack behind the picture on screen is the one described. */
  it('follows the stack of the shown picture', async () => {
    render(<TargetDetailsManager selectedTarget="NGC 2403" stackPath="/stacks/old.fits" />);
    expect(await screen.findByText('14 × 60″')).toBeTruthy();
    expect(screen.queryByText('20 × 300″')).toBeNull();
    expect(headerMock).toHaveBeenCalledWith('NGC 2403', '/stacks/old.fits', expect.anything());
  });

  /** A summary that does not add up to the stack is not shown; the stack's own count is. */
  it('gives the frame count alone when the exposure times are not known', async () => {
    summaryMock.mockResolvedValue({ exposure_groups: [group(300, 35), group(60, 14)] });
    render(<TargetDetailsManager selectedTarget="NGC 2403" />);
    expect(await screen.findByText('20 frames')).toBeTruthy();
    expect(screen.queryByText('35 × 300″')).toBeNull();
  });

  /** A target with no stack lists every picture of the library. */
  it('lists the library pictures when there is no stack', async () => {
    targetMock.mockResolvedValue({ ...target, stacks: [] });
    render(<TargetDetailsManager selectedTarget="NGC 2403" />);
    expect(await screen.findByText('35 × 300″')).toBeTruthy();
    expect(screen.getByText('1 × 30″')).toBeTruthy();
    expect(summaryMock).not.toHaveBeenCalled();
  });
});
