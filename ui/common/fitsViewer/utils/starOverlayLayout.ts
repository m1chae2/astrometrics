/**
 * @file starOverlayLayout.ts
 * @description Pure helpers for the star overlay on the FITS viewer: where a
 * star lands on screen, which stars are in view, which of them get a text
 * label (the most important first, with a cap that grows as you zoom in), what
 * each label says and where its badge goes, and which star the pointer is over.
 */
import { AstrometryOverlayStar } from '../../services/astronomyService';
import { formatStarListLabel } from '../../utils/starDisplayFormat';

/**
 * The viewer area, in square screen pixels, that gets one text label. The label count follows the
 * area on screen, not the zoom, so a zoomed view is as calm as the fitted one. A typical viewer of
 * 800 by 1000 pixels (800000 square pixels) gives 20 labels, the density the user liked at the fitted view.
 */
export const LABEL_AREA_PX2 = 40000;

/** Smallest empty gap, in screen pixels, kept between two labels (and between a label and a reticle). */
export const LABEL_GAP_PX = 6;

/** Terms of a star name that mark a Bayer or Flamsteed designation (Greek letters, as the catalogs write them). */
const BAYER_PATTERN = /^(?:alf|bet|gam|del|eps|zet|eta|tet|iot|kap|lam|mu\.?|nu\.?|ksi|omi|pi\.?|rho|sig|tau|ups|phi|chi|psi|ome|alpha|beta|gamma|delta|epsilon|zeta|theta|iota|kappa|lambda|xi|omicron|sigma|upsilon|omega)\b/i;

/** A Flamsteed number with its constellation, such as "61 Cyg". */
const FLAMSTEED_PATTERN = /^\d{1,3}\s+[A-Z][a-z]{2}\b/;

/** Pointer distance, in screen pixels, within which a star circle counts as hovered. */
export const STAR_HIT_RADIUS_PX = 8;

/** Badge height in screen pixels, as StarLabelLayer draws it. */
export const BADGE_HEIGHT_PX = 24;

/** Distance from the star to the near edge of its badge, in screen pixels. */
const BADGE_OFFSET_PX = 20;

/** Largest reticle reach from the star center, in screen pixels (ring radius 15 plus the 6 pixel ticks). */
const RETICLE_REACH_PX = 21;

/** How a star's image position maps to the screen. */
export interface StarScreenTransform {
  /** Screen pixels per image pixel, horizontally. */
  scaleX: number;
  /** Screen pixels per image pixel, vertically. */
  scaleY: number;
  /** Screen x of the image's left edge. */
  panX: number;
  /** Screen y of the image's top edge. */
  panY: number;
  /** Width of the viewport in screen pixels. */
  viewWidth: number;
  /** Height of the viewport in screen pixels. */
  viewHeight: number;
}

/**
 * Gives an overlay star's place on the picture, counted from 0 at its top-left corner.
 *
 * The backend sends overlay stars in 1-based pixels, as FITS and DS9 count them (the center of the
 * first pixel is 1, 1). Drawing counts from 0, so this is the one place that takes the 1 off.
 *
 * @param star The star's 1-based column and row.
 * @returns The same place, counted from 0.
 */
export function overlayPicturePoint(star: { x: number; y: number }): { x: number; y: number } {
  return { x: star.x - 1, y: star.y - 1 };
}

/**
 * Converts a star's image position to a screen position.
 *
 * @param star The overlay star, in 1-based pixels.
 * @param transform The current image-to-screen mapping.
 * @returns The screen x and y.
 */
export function starScreenPosition(
  star: AstrometryOverlayStar,
  transform: StarScreenTransform
): { x: number; y: number } {
  const point = overlayPicturePoint(star);
  return {
    x: transform.panX + point.x * transform.scaleX,
    y: transform.panY + point.y * transform.scaleY
  };
}

/**
 * Tells whether a screen position is inside the viewport.
 *
 * @param position Screen x and y.
 * @param transform The current image-to-screen mapping (for the viewport size).
 * @returns True when the position is in view.
 */
export function isInView(position: { x: number; y: number }, transform: StarScreenTransform): boolean {
  return position.x >= 0 && position.y >= 0
    && position.x <= transform.viewWidth && position.y <= transform.viewHeight;
}

/**
 * Ranks how important a star's name is: lower is more important.
 *
 * 0 is a proper name, 1 a Bayer or Flamsteed designation, 2 an HD or HIP number,
 * 3 a Tycho (TYC) number and 4 any other catalog name.
 *
 * @param name The star's name as the backend gave it.
 * @returns The rank, 0 to 4.
 */
export function starNameRank(name: string): number {
  const text = (name ?? '').replace(/^\*\s*/, '').trim();
  if (/^(?:HD|HIP)\b/i.test(text)) return 2;
  if (/^TYC\b/i.test(text)) return 3;
  if (BAYER_PATTERN.test(text) || FLAMSTEED_PATTERN.test(text)) return 1;
  // A name with no digit is a proper name (Vega, Albireo); any other catalog name has a number.
  return text && !/\d/.test(text) ? 0 : 4;
}

/**
 * Gives the most labels a view can carry.
 *
 * It is the viewer's area divided by `LABEL_AREA_PX2`, so the labels on screen keep the same density
 * at every zoom.
 *
 * @param transform The current image-to-screen mapping (for the viewer size).
 * @returns The label cap, at least 1.
 */
export function labelBudgetForView(transform: StarScreenTransform): number {
  return Math.max(1, Math.round((transform.viewWidth * transform.viewHeight) / LABEL_AREA_PX2));
}

/** A rectangle on screen. */
export interface ScreenBox { left: number; right: number; top: number; bottom: number }

/**
 * Gives the screen area a star's reticle and badge cover, with the minimum gap around it.
 *
 * @param position The star's screen position.
 * @param badgeWidth The badge width.
 * @param viewWidth The viewer width (a badge flips to the left near the right edge).
 * @returns The box that holds the reticle and the badge.
 */
function labelFootprint(position: { x: number; y: number }, badgeWidth: number, viewWidth: number): ScreenBox {
  const badgeLeft = position.x + computeBadgePlacement(position.x, badgeWidth, viewWidth);
  const half = BADGE_HEIGHT_PX / 2;
  const gap = LABEL_GAP_PX / 2;
  return {
    left: Math.min(badgeLeft, position.x - RETICLE_REACH_PX) - gap,
    right: Math.max(badgeLeft + badgeWidth, position.x + RETICLE_REACH_PX) + gap,
    top: Math.min(position.y - half, position.y - RETICLE_REACH_PX) - gap,
    bottom: Math.max(position.y + half, position.y + RETICLE_REACH_PX) + gap
  };
}

/**
 * Chooses which stars get a text label.
 *
 * Only stars inside the viewport are considered. They are ranked by the
 * importance of their names (proper names, Bayer and Flamsteed, HD and HIP,
 * TYC, then the rest), then by catalog brightness (`gMag`, brighter first),
 * then in the order given. The count is capped by the viewer's area. A star whose
 * badge or reticle would touch an already chosen badge or reticle (with a minimum gap) is
 * skipped. The selected star, when in view, is always labeled first.
 *
 * @param stars All overlay stars, most trustworthy first.
 * @param transform The current image-to-screen mapping.
 * @param estimateLabelWidth Gives a star's badge width in screen pixels.
 * @param budget The most labels to choose; the view's cap when omitted.
 * @param isSelected Tells whether a star is the selected one.
 * @param reservedBoxes Screen areas already taken (the badges of object labels); no label may touch them.
 * @returns The ids of the stars to label.
 */
export function chooseLabeledStarIds(
  stars: readonly AstrometryOverlayStar[],
  transform: StarScreenTransform,
  estimateLabelWidth: (star: AstrometryOverlayStar) => number,
  budget: number = labelBudgetForView(transform),
  isSelected: (star: AstrometryOverlayStar) => boolean = () => false,
  reservedBoxes: readonly ScreenBox[] = []
): Set<string> {
  const chosen = new Set<string>();
  const boxes: ScreenBox[] = [...reservedBoxes];
  const candidates: Array<{ star: AstrometryOverlayStar; rank: number; magnitude: number; index: number; selected: boolean }> = [];
  stars.forEach((star, index) => {
    if (!isInView(starScreenPosition(star, transform), transform)) return;
    candidates.push({
      star, index, selected: isSelected(star), rank: starNameRank(star.name),
      magnitude: typeof star.gMag === 'number' ? star.gMag : Number.POSITIVE_INFINITY
    });
  });
  candidates.sort((a, b) => Number(b.selected) - Number(a.selected)
    || a.rank - b.rank || a.magnitude - b.magnitude || a.index - b.index);
  for (const { star } of candidates) {
    // The selected star is always labeled, even when the objects have used the whole budget.
    if (chosen.size >= budget && !isSelected(star)) break;
    const box = labelFootprint(starScreenPosition(star, transform), estimateLabelWidth(star), transform.viewWidth);
    const overlaps = boxes.some(
      (other) => box.left < other.right && box.right > other.left
        && box.top < other.bottom && box.bottom > other.top
    );
    if (overlaps && !isSelected(star)) continue;
    boxes.push(box);
    chosen.add(star.id);
  }
  return chosen;
}

/**
 * Finds the star circle nearest the pointer.
 *
 * @param stars All overlay stars.
 * @param transform The current image-to-screen mapping.
 * @param pointerX Pointer x in viewport pixels.
 * @param pointerY Pointer y in viewport pixels.
 * @param radius Largest distance, in screen pixels, that counts as a hit.
 * @returns The nearest star within the radius, or null.
 */
export function findStarNearPointer(
  stars: readonly AstrometryOverlayStar[],
  transform: StarScreenTransform,
  pointerX: number,
  pointerY: number,
  radius: number = STAR_HIT_RADIUS_PX
): AstrometryOverlayStar | null {
  let best: AstrometryOverlayStar | null = null;
  let bestDistance = radius * radius;
  for (const star of stars) {
    const position = starScreenPosition(star, transform);
    const dx = position.x - pointerX;
    const dy = position.y - pointerY;
    const distance = dx * dx + dy * dy;
    if (distance <= bestDistance) {
      bestDistance = distance;
      best = star;
    }
  }
  return best;
}

/**
 * Shortens long catalog identifiers for HUD reticle badges.
 *
 * Shortens coordinate names from common surveys (2MASS, GPM, SDSS) while
 * keeping enough digits that two stars in one field never share a label, and delegating to standard
 * catalog label formatters for Gaia and unnamed field detections.
 *
 * @param name Full star name or catalog identifier.
 * @returns Concise, human-readable display label.
 */
export function formatStarDisplayName(name: string): string {
  if (!name) return '';
  name = withoutClusterPrefix(name);
  // Survey names encode the star's position. Keep whole seconds of RA and
  // Dec (a few arcseconds), so two stars in one field never share a label:
  // 2MASS J16413289+3626285 -> 2MASS 164132+362628.
  const massMatch = name.match(/2MASS\s*J?([0-9]{6})[0-9]*([+-][0-9]{6})[0-9]*/i);
  if (massMatch) {
    return `2MASS ${massMatch[1]}${massMatch[2]}`;
  }
  // GPM 258.328551+36.535702 -> GPM 258.329+36.536 (degrees to about 4 arcseconds).
  const gpmMatch = name.match(/GPM\s*([0-9]+\.[0-9]+)([+-][0-9]+\.[0-9]+)/i);
  if (gpmMatch) {
    return `GPM ${Number(gpmMatch[1]).toFixed(3)}${gpmMatch[2][0]}${Math.abs(Number(gpmMatch[2])).toFixed(3)}`;
  }
  // SDSS J164132.89+362628.5 -> SDSS 164132+362628.
  const sdssMatch = name.match(/SDSS\s*J?([0-9]{6})[0-9.]*([+-][0-9]{6})[0-9.]*/i);
  if (sdssMatch) {
    return `SDSS ${sdssMatch[1]}${sdssMatch[2]}`;
  }
  return formatStarListLabel(name);
}

/**
 * Removes a cluster member's verbose prefix from a star name.
 *
 * @param name The star name, such as "CI* NGC 6205 KAD 656".
 * @returns The name without the prefix, such as "KAD 656"; any other name as it is.
 */
export function withoutClusterPrefix(name: string): string {
  const clusterMemberMatch = name.match(/^(?:CI\*|Cl\*)\s*(?:NGC\s*\d+|IC\s*\d+|M\s*\d+)\s+(.+)$/i);
  return clusterMemberMatch ? clusterMemberMatch[1].trim() : name;
}

/**
 * Checks if a given overlay star matches the currently selected star identifier.
 *
 * The match is exact and ignores case: the star's own id, its library record id, its name, or
 * its name with cluster prefixes removed (so "Cl* NGC 6205 KAD 656" matches "KAD 656").
 * It never matches part of an id, so "detection-5" does not select "detection-50". The shortened
 * display name is not compared: "Gaia DR3 ...155136" stands for every Gaia star whose number ends
 * that way, so comparing it selected several stars at once.
 *
 * @param star Astrometry overlay star item.
 * @param selectedId Target selected star identifier string.
 * @returns True if star matches the selection.
 */
export function isStarSelected(star: AstrometryOverlayStar, selectedId?: string | null): boolean {
  if (!selectedId) return false;
  const wanted = selectedId.trim().toLowerCase();
  if (!wanted) return false;
  const keys = [star.id || '', star.libraryId || '', star.name || ''].map((key) => key.trim().toLowerCase());
  if (keys.includes(wanted)) return true;

  // Compare the names without cluster prefixes (e.g. "Cl* NGC 6205 KAD 656" and "CI* NGC 6205 KAD 656"
  // both become "KAD 656"), never the shortened display names.
  const normSelected = withoutClusterPrefix(selectedId.trim()).toLowerCase();
  const normStarName = withoutClusterPrefix((star.name || star.id).trim()).toLowerCase();
  return Boolean(normSelected && normStarName && normSelected === normStarName);
}

/**
 * Calculates badge horizontal offset (badgeX) relative to the star reticle.
 * Defaults to placing the badge on the right side of the reticle (+20px) unless it
 * would overflow the right edge of the container viewport, in which case it flips left.
 *
 * @param screenX Horizontal position of the star in screen/container pixels.
 * @param badgeWidth Rendered width of the star label badge.
 * @param containerW Width of the containing viewport element.
 * @returns Offset in pixels from star center to badge origin.
 */
export function computeBadgePlacement(screenX: number, badgeWidth: number, containerW: number): number {
  const fitsRight = screenX + 20 + badgeWidth <= containerW;
  if (fitsRight) return 20;
  const fitsLeft = screenX - 20 - badgeWidth >= 0;
  if (fitsLeft || containerW <= 0) return -badgeWidth - 20;
  // Neither side has room: keep the badge inside the viewer, even if it covers the star.
  const left = Math.min(Math.max(0, screenX + 20), Math.max(0, containerW - badgeWidth));
  return left - screenX;
}

/**
 * Places a hover tooltip beside the pointer and keeps it inside the viewer.
 *
 * The tooltip sits below and to the right of the pointer. Near the right edge it flips to the left
 * of the pointer, and near the bottom edge it flips above it. If it still does not fit, it is
 * pulled back inside the viewer.
 *
 * @param point The pointer, in viewer pixels.
 * @param width The tooltip's width in screen pixels.
 * @param height The tooltip's height in screen pixels.
 * @param containerW The viewer's width.
 * @param containerH The viewer's height.
 * @returns The tooltip's left and top, in viewer pixels.
 */
export function computeTooltipPlacement(
  point: { x: number; y: number }, width: number, height: number, containerW: number, containerH: number
): { left: number; top: number } {
  const gap = 12;
  let left = point.x + gap + width <= containerW ? point.x + gap : point.x - gap - width;
  let top = point.y + gap + height <= containerH ? point.y + gap : point.y - gap - height;
  left = Math.max(0, Math.min(left, containerW - width));
  top = Math.max(0, Math.min(top, containerH - height));
  return { left, top };
}

/**
 * Estimates the width of a hover tooltip from its text.
 *
 * @param text The tooltip text.
 * @returns The width in screen pixels, with the padding and border.
 */
export function estimateTooltipWidth(text: string): number {
  return Math.ceil(text.length * 7 + 18);
}

/**
 * Estimates the width of a star's label badge.
 *
 * @param star Astrometry overlay star item.
 * @returns Badge width in screen pixels.
 */
export function estimateBadgeWidth(star: AstrometryOverlayStar): number {
  const nameLength = formatStarDisplayName(star.name).length;
  return Math.max(56, nameLength * 7.6 + 26);
}
