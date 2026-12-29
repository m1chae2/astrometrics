/**
 * @module alignmentMatch
 * @fileoverview Decides whether a picked sky object and a session's alignment point are the same target,
 * and picks the parts of an alignment that the sky map draws.
 */

import { PlacedAlignment, PlanetariumSource } from '../../common/types/planetariumTypes';
import { Alignment, AlignmentAttempt } from '../../common/types/backendTypes';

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
 * @param {PlacedAlignment[]} sessions The alignment points of the chosen session.
 * @param {PlanetariumSource} source The picked object.
 * @returns {PlacedAlignment | null} The matching point, or null.
 */
export function findAlignmentForSource(
  sessions: PlacedAlignment[],
  source: PlanetariumSource,
): PlacedAlignment | null {
  return sessions.find((session) => isSameTarget(session.target_name, source.name) || isSameTarget(session.target_name, source.id)) ?? null;
}

/**
 * Keeps the alignments that have a place on the sky. One whose plate solves all failed has none.
 *
 * @param {Alignment[]} alignments The alignments of a night.
 * @returns {PlacedAlignment[]} Those that can be drawn.
 */
export function placedAlignments(alignments: Alignment[]): PlacedAlignment[] {
  return alignments.filter((alignment): alignment is PlacedAlignment =>
    alignment.mean_ra_deg != null && alignment.mean_dec_deg != null && alignment.initial_error_arcsec != null);
}

/**
 * Gives the first measured offset of an alignment: the error right after the slew.
 *
 * @param {Alignment} alignment The alignment.
 * @returns {AlignmentAttempt | undefined} The offset, or undefined when none was measured.
 */
export function firstOffsetOf(alignment: Alignment): AlignmentAttempt | undefined {
  const first = alignment.time_series?.[0];
  if (!first) return undefined;
  return {
    status: 'aligned',
    delta_ra_arcsec: first.delta_ra_arcsec,
    delta_dec_arcsec: first.delta_dec_arcsec,
    pointing_error_arcsec: first.total_error_arcsec,
    timestamp: first.timestamp,
  };
}
