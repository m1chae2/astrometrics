/**
 * @file test_stackFrames.test.tsx
 * @description Checks that the Information panel's Frames and Exposure describe the same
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

/** Gives one exposure of a stack summary with its number of frames. */
const exposure = (exposure_s: number, frames: number) => ({ exposure_s, frames });

/** The values of the rows under Frames, each as "filter: exposures". */
const frameRows = () => {
  const section = screen.getByText('Frames').closest('section') as HTMLElement;
  return Array.from(section.querySelectorAll('dt'))
    .map((term) => `${term.textContent}: ${term.nextElementSibling?.textContent?.replace(/\u00a0/g, ' ')}`);
};

describe('Frames of the shown stack', () => {
  beforeEach(() => {
    targetMock.mockReset().mockResolvedValue(target);
    headerMock.mockReset().mockResolvedValue([{ key: 'EXPTIME', value: '6000' }]);
    summaryMock.mockReset().mockImplementation(async (_target: string, path: string) => (
      { frame_exposures: path === '/stacks/new.fits' ? [exposure(300, 20)] : [exposure(60, 14)] }
    ));
  });
  afterEach(cleanup);

  /** Without a chosen picture, the newest stack's frames are listed. */
  it('lists the frames of the newest stack, matching its exposure time', async () => {
    render(<TargetDetailsManager selectedTarget="NGC 2403" />);
    expect(await screen.findByText('20 × 300 s')).toBeTruthy();
    expect(await screen.findByText('1 h 40 min')).toBeTruthy();
    expect(frameRows()).toEqual(['L: 20 × 300 s']);
    expect(summaryMock).toHaveBeenCalledWith('NGC 2403', '/stacks/new.fits');
  });

  /** One row for each filter holds every exposure, the longest first, as the backend counts them. */
  it('lists the exposures of a filter in one row, the longest first', async () => {
    targetMock.mockResolvedValue({ ...target, stacks: [{ ...target.stacks[0], frames_stacked: 48 }] });
    summaryMock.mockResolvedValue({
      frame_exposures: [exposure(300, 33), exposure(60, 14), exposure(30, 1)],
      // The job's groups took the 30 s frame into the 60 s ones, so they hold an average.
      exposure_groups: [{ exposure_s: 58, frames_stacked: 15 }, { exposure_s: 300, frames_stacked: 33 }],
    });
    render(<TargetDetailsManager selectedTarget="NGC 2403" />);
    expect(await screen.findByText('33 × 300 s, 14 × 60 s, 1 × 30 s')).toBeTruthy();
    expect(screen.queryByText(/58/)).toBeNull();
  });

  /** The stack behind the picture on screen is the one described. */
  it('follows the stack of the shown picture', async () => {
    render(<TargetDetailsManager selectedTarget="NGC 2403" stackPath="/stacks/old.fits" />);
    expect(await screen.findByText('14 × 60 s')).toBeTruthy();
    expect(screen.queryByText('20 × 300 s')).toBeNull();
    expect(headerMock).toHaveBeenCalledWith('NGC 2403', '/stacks/old.fits', expect.anything());
  });

  /** Exposures that do not add up to the stack are not shown; the stack's own count is. */
  it('gives the frame count alone when the exposure times are not known', async () => {
    summaryMock.mockResolvedValue({ frame_exposures: [] });
    render(<TargetDetailsManager selectedTarget="NGC 2403" />);
    expect(await screen.findByText('20 frames')).toBeTruthy();
    expect(screen.queryByText(/×/)).toBeNull();
  });

  /** A target with no stack lists every picture of the library, a short exposure with its length. */
  it('lists the library pictures when there is no stack', async () => {
    targetMock.mockResolvedValue({ ...target, stacks: [], frames: [...target.frames, ...pictures(3, 0.2)] });
    render(<TargetDetailsManager selectedTarget="NGC 2403" />);
    expect(await screen.findByText('35 × 300 s, 14 × 60 s, 1 × 30 s, 3 × 0.2 s')).toBeTruthy();
    expect(summaryMock).not.toHaveBeenCalled();
  });
});
