/**
 * @module horizonCheck
 * @fileoverview What a check of which targets are below the horizon gives, and how target names are matched
 * in it. The Planetarium works the check out; the target list filter reads it.
 */

/**
 * Turns a target name into a key for matching, so "M 31", "m 31" and "M  31 "
 * all match. The target list and the sky map's target list come from two
 * different requests, so their names may differ in case or spacing.
 *
 * @param {string} name - A target name.
 * @returns {string} The name in lower case with runs of spaces made single and the ends trimmed.
 */
export const normalizeTargetName = (name: string): string => name.trim().replace(/\s+/g, ' ').toLowerCase();

/**
 * The result of a horizon check: which targets are under the horizon, and
 * which ones could be checked at all (a target with no coordinates cannot).
 */
export interface HorizonCheck {
  /** Normalized names (see {@link normalizeTargetName}) of targets at or under the horizon. */
  belowHorizon: Set<string>;
  /** Normalized names of every target that had coordinates and was checked. */
  checked: Set<string>;
}
