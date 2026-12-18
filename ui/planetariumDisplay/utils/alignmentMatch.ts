/**
 * @module alignmentMatch
 * @fileoverview Decides whether a picked sky object and a session's alignment point are the same target.
 */

import { PlanetariumSource } from '../../common/types/planetariumTypes';
import { AlignmentTargetSession } from '../../common/types/backendTypes';

/**
 * Reduces a target name to letters and digits in lower case, so "M 31", "M31" and
 * "Sync: M 31" all compare equal.
 *
 * @param {string} name The name or id.
 * @returns {string} The comparison key.
 */
export function targetNameKey(name: string): string {
  return name.replace(/^\s*sync:\s*/i, '').toLowerCase().replace(/[^a-z0-9]/g, '');
}

/**
 * Tells whether two names point at the same target.
 *
 * @param {string} first One name or id.
 * @param {string} second The other name or id.
 * @returns {boolean} True when the reduced names match and are not empty.
 */
export function isSameTarget(first: string, second: string): boolean {
  const firstKey = targetNameKey(first);
  return firstKey !== '' && firstKey === targetNameKey(second);
}

/**
 * Finds the session alignment point for a picked object.
 *
 * Only sessions in the list are searched. The list is empty when no session is chosen in
 * the toolbar, so no alignment data shows then.
 *
 * @param {AlignmentTargetSession[]} sessions The alignment points of the chosen session.
 * @param {PlanetariumSource} source The picked object.
 * @returns {AlignmentTargetSession | null} The matching point, or null.
 */
export function findAlignmentForSource(
  sessions: AlignmentTargetSession[],
  source: PlanetariumSource,
): AlignmentTargetSession | null {
  return sessions.find((session) => isSameTarget(session.targetName, source.name) || isSameTarget(session.targetName, source.id)) ?? null;
}
