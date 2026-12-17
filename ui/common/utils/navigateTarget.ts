/**
 * @file navigateTarget.ts
 * @description Selects a target on the display that a backend "navigate"
 * request opens.
 *
 * The backend's `ui:navigate` sends a `navigate-mode` socket event with the
 * display to show and, optionally, a target. The app switches the display
 * itself; this file turns the target into the hand-off that display already
 * understands, so it opens on that target and not on the first one in its list:
 * - Planetarium: `showOnSky` (centers the sky map on the target and selects it).
 * - Astronomy Manager: `astronomySelectTarget` (the target browser picks it).
 * - Image Viewer and Image Processing: `targetSelected`. These two follow the
 *   shared target, and `TargetProvider` adopts the target from this hand-off
 *   the same way it does when the user picks one.
 * - Observatory Manager, Observation Manager and Command Console have no target
 *   list, so they ignore the target.
 *
 * Each request waits in the hand-off store, so it still arrives when the
 * display was hidden, paused or not yet loaded when it was sent.
 */

import { postHandoff } from './displayHandoffStore';

/** The hand-off kind that asks the Astronomy Manager to show one target's stars. */
export const ASTRONOMY_SELECT_TARGET_KIND = 'astronomySelectTarget';

/** What the `astronomySelectTarget` hand-off carries. */
export interface AstronomySelectTargetPayload {
  /** The id of the target to select, such as `'M 31'`. */
  targetId: string;
}

/**
 * Posts the hand-off that selects a target on the display a navigate request opened.
 *
 * @param mode The display that was opened, such as `'Astronomy Manager'`.
 * @param target The target to select. Nothing is posted when it is empty.
 * @param fovDeg For the Planetarium only: how wide the sky map shows, in degrees.
 *     Left out, the map keeps its zoom.
 * @return True when a hand-off was posted, false when the display has no target to select.
 */
export function postNavigateTarget(mode: string, target: string | null | undefined, fovDeg?: number): boolean {
  if (!target) return false;
  switch (mode) {
    case 'Planetarium':
      postHandoff('Planetarium', 'showOnSky', { targetId: target, fovDeg });
      return true;
    case 'Astronomy Manager':
      postHandoff<AstronomySelectTargetPayload>('Astronomy Manager', ASTRONOMY_SELECT_TARGET_KIND, {
        targetId: target,
      });
      return true;
    case 'Image Viewer':
    case 'Image Processing':
      postHandoff(mode, 'targetSelected', { targetId: target });
      return true;
    default:
      return false;
  }
}
