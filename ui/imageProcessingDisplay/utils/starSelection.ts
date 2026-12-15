/**
 * @file starSelection.ts
 * @description The star picked on a picture is saved with the target it was picked on, so it shows as
 * selected on that target only and never follows the user to another target. These helpers write and
 * read that saved text.
 */

/** Separates the target from the star in the saved text; neither a target id nor a star id holds it. */
const SEPARATOR = '\n';

/**
 * Writes a star selection with its target, for saving.
 *
 * @param targetId The target the star was picked on.
 * @param starId The star's id or name.
 * @returns The text to save, or null when either is missing (nothing is selected then).
 */
export function encodeStarSelection(targetId: string | null | undefined, starId: string | null | undefined): string | null {
  if (!targetId || !starId) return null;
  return `${targetId}${SEPARATOR}${starId}`;
}

/**
 * Reads the selected star for one target from the saved text.
 *
 * @param saved The saved text, or null.
 * @param targetId The target shown.
 * @returns The star's id when it was picked on this target; null for another target, for nothing saved,
 *   or for text saved before the target was kept with it.
 */
export function starSelectedOn(saved: string | null, targetId: string | null | undefined): string | null {
  if (!saved || !targetId) return null;
  const cut = saved.indexOf(SEPARATOR);
  if (cut < 0) return null;
  return saved.slice(0, cut) === targetId ? saved.slice(cut + SEPARATOR.length) || null : null;
}
