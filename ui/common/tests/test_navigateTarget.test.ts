/**
 * @file test_navigateTarget.test.ts
 * @description Checks that a backend "navigate" request with a target posts the
 * hand-off that selects the target on the display it opens, and that displays
 * with no target list get nothing.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';
import { observeHandoffs, peekHandoffs, resetHandoffsForTests } from '../utils/displayHandoffStore';
import { ASTRONOMY_SELECT_TARGET_KIND, postNavigateTarget } from '../utils/navigateTarget';

describe('postNavigateTarget', () => {
  afterEach(() => {
    resetHandoffsForTests();
  });

  /** The Astronomy Manager gets its own target hand-off. */
  it('asks the Astronomy Manager to select the target', () => {
    expect(postNavigateTarget('Astronomy Manager', 'Navi')).toBe(true);
    const waiting = peekHandoffs('Astronomy Manager', ASTRONOMY_SELECT_TARGET_KIND);
    expect(waiting).toHaveLength(1);
    expect(waiting[0].payload).toEqual({ targetId: 'Navi' });
  });

  /** The Image Viewer and Image Processing get the shared-target hand-off that TargetProvider adopts. */
  it.each(['Image Viewer', 'Image Processing'])('sets the shared target for %s', (mode) => {
    const seen = vi.fn();
    const stop = observeHandoffs('targetSelected', seen);
    expect(postNavigateTarget(mode, 'M 31')).toBe(true);
    stop();
    expect(seen).toHaveBeenCalledTimes(1);
    expect(seen.mock.calls[0][0]).toMatchObject({ display: mode, payload: { targetId: 'M 31' } });
  });

  /** The Planetarium keeps its "show on sky" hand-off, with the zoom when one is given. */
  it('shows the target on the Planetarium sky with the zoom', () => {
    expect(postNavigateTarget('Planetarium', 'M 81', 2)).toBe(true);
    expect(peekHandoffs('Planetarium', 'showOnSky')[0].payload).toEqual({ targetId: 'M 81', fovDeg: 2 });
  });

  /** A star goes with the target: Image Processing shows it on a stack, the Astronomy Manager opens it. */
  it('hands a star to Image Processing and the Astronomy Manager', () => {
    expect(postNavigateTarget('Image Processing', 'M 31', undefined, 'star-7')).toBe(true);
    expect(peekHandoffs('Image Processing', 'targetSelected')[0].payload).toEqual({
      targetId: 'M 31',
      focusLibraryStarId: 'star-7',
    });
    expect(postNavigateTarget('Astronomy Manager', 'M 31', undefined, 'star-7')).toBe(true);
    expect(peekHandoffs('Astronomy Manager', 'astronomySelectStar')[0].payload).toEqual({
      starId: 'star-7',
      targetId: 'M 31',
    });
  });

  /** Displays with no target list ignore the target.  */
  it.each(['Observatory Manager', 'Observation Manager'])('ignores the target for %s', (mode) => {
    const seen = vi.fn();
    const stop = observeHandoffs('targetSelected', seen);
    expect(postNavigateTarget(mode, 'M 31')).toBe(false);
    stop();
    expect(seen).not.toHaveBeenCalled();
    expect(peekHandoffs(mode, 'targetSelected')).toHaveLength(0);
  });

  /** No target means no hand-off, whatever the display. */
  it('posts nothing when no target is given', () => {
    expect(postNavigateTarget('Astronomy Manager', '')).toBe(false);
    expect(postNavigateTarget('Planetarium', undefined)).toBe(false);
    expect(peekHandoffs('Astronomy Manager', ASTRONOMY_SELECT_TARGET_KIND)).toHaveLength(0);
    expect(peekHandoffs('Planetarium', 'showOnSky')).toHaveLength(0);
  });
});
