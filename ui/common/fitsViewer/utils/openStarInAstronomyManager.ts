/**
 * @file openStarInAstronomyManager.ts
 * @description Opens a star that was clicked on a picture in the Astronomy Manager. A star with photometry
 * opens with its light curve; a star with only a library record opens its star card. Image Processing and
 * the Image Viewer share it.
 */
import type { AstrometryOverlayStar } from '../../services/astronomyService';
import { navigateToElement } from '../../utils/displayCoordinator';

/**
 * Hands a clicked star to the Astronomy Manager and shows that display.
 *
 * @param star The star clicked. A star with no library record (`libraryId`) has nothing to open.
 * @param targetId The target shown, or null.
 * @returns True when the star was handed over, false when it has no library record.
 */
export function openStarInAstronomyManager(star: AstrometryOverlayStar, targetId: string | null): boolean {
  const recordId = star.library_id;
  if (!recordId) return false;
  // The hand-off store carries the star to the Astronomy Manager, which may be hidden or in another window.
  void navigateToElement({
    targetDisplay: 'Astronomy Manager',
    targetElement: 'spectrumViewer',
    action: 'astronomySelectStar',
    payload: { starId: recordId, targetId },
    toast: {
      message: `Opening ${star.name || recordId} in Astronomy Manager`,
      type: 'info',
      title: 'Astrometry',
    },
  });
  return true;
}
