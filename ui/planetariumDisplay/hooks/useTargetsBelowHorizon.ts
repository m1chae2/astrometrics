/**
 * @module useTargetsBelowHorizon
 * @fileoverview Works out which library targets are under the horizon at the
 * Planetarium's planning time, for the "Below" badge and the "Only targets
 * above the horizon" filter in the target list.
 */

import { useEffect, useMemo, useRef, useState } from 'react';
import { useIsDisplayActive } from '../../common/context/DisplayActiveContext';
import type { ObserverLocation, PlanetariumTarget } from '../../common/types/planetariumTypes';
import { calculateLST } from '../utils/siderealTime';
import { getAltAz } from '../utils/projectionMath';
import { normalizeTargetName, type HorizonCheck } from '../../common/starBrowser/horizonCheck';

/** How often, in milliseconds, the live (Now) check runs again. Targets move slowly, so once a minute is enough. */
const LIVE_REFRESH_INTERVAL_MS = 60_000;

export { normalizeTargetName, type HorizonCheck };

/** The altitudes a target must lie between, in degrees: above the lowest, and not above the highest. */
export interface AltitudeRange {
  lowest: number;
  highest: number;
}

/** Above the horizon, however high. */
const SKY: AltitudeRange = { lowest: 0, highest: 90 };

/**
 * Finds the targets that are at or under the horizon (altitude of 0 degrees
 * or less), or outside another range of altitudes, for an observer at one moment. This is a pure function, so it can
 * be tested without React.
 *
 * @param {PlanetariumTarget[]} targets - Targets with Right Ascension and Declination in degrees.
 * @param {number} latitude - Observer latitude in degrees.
 * @param {number} longitude - Observer longitude in degrees (negative = west).
 * @param {Date} moment - The time to check.
 * @param {AltitudeRange} [range] - The altitudes that count as up. Left out, the whole sky above the horizon.
 * @returns {HorizonCheck} The targets under the horizon and the targets that were checked.
 */
export const findTargetsBelowHorizon = (
  targets: PlanetariumTarget[],
  latitude: number,
  longitude: number,
  moment: Date,
  range: AltitudeRange = SKY,
): HorizonCheck => {
  const localSiderealTime = calculateLST(moment, 0, longitude);
  const belowHorizon = new Set<string>();
  const checked = new Set<string>();
  for (const target of targets) {
    if (!Number.isFinite(target.ra) || !Number.isFinite(target.dec)) continue;
    const key = normalizeTargetName(target.id);
    checked.add(key);
    const { alt } = getAltAz(target.ra, target.dec, localSiderealTime, latitude);
    if (alt <= range.lowest || alt > range.highest) belowHorizon.add(key);
  }
  return { belowHorizon, checked };
};

/**
 * Keeps the horizon check up to date for the Planetarium's target list.
 *
 * With a fixed planning time, it checks once for that time. In live (Now)
 * mode, it checks again about once a minute, but not while the Planetarium is hidden. It
 * checks once as soon as the Planetarium is shown again.
 *
 * @param {PlanetariumTarget[]} targets - The library targets with coordinates.
 * @param {ObserverLocation | null | undefined} location - The observer's site. With no site the result is null.
 * @param {boolean} isLocationReady - False while the site is still loading. Then the result is null.
 * @param {string | null} planningTime - The planning time (a date string), or null for Now.
 * @param {number} [lowest] - The altitude a target must be above, in degrees.
 * @param {number} [highest] - The altitude a target must not be above, in degrees.
 * @returns {HorizonCheck | null} The check, or null when the site is not known yet.
 */
export const useTargetsBelowHorizon = (
  targets: PlanetariumTarget[],
  location: ObserverLocation | null | undefined,
  isLocationReady: boolean,
  planningTime: string | null,
  lowest = SKY.lowest,
  highest = SKY.highest,
): HorizonCheck | null => {
  // Bumped once a minute in live mode so the check runs again with the new clock time.
  const [liveTick, setLiveTick] = useState<number>(0);

  const isDisplayActive = useIsDisplayActive();
  const wasDisplayActive = useRef<boolean>(isDisplayActive);

  // Coming back into view, the clock time is out of date, so check once at once.
  useEffect(() => {
    if (isDisplayActive && !wasDisplayActive.current) setLiveTick((tick) => tick + 1);
    wasDisplayActive.current = isDisplayActive;
  }, [isDisplayActive]);

  useEffect(() => {
    if (planningTime !== null || !isDisplayActive) return undefined;
    const intervalId = window.setInterval(() => setLiveTick((tick) => tick + 1), LIVE_REFRESH_INTERVAL_MS);
    return () => window.clearInterval(intervalId);
  }, [planningTime, isDisplayActive]);

  const latitude = location?.latitude;
  const longitude = location?.longitude;

  return useMemo(() => {
    if (!isLocationReady || !Number.isFinite(latitude) || !Number.isFinite(longitude)) return null;
    const moment = planningTime === null ? new Date() : new Date(planningTime);
    return findTargetsBelowHorizon(targets, latitude as number, longitude as number, moment, { lowest, highest });
    // liveTick is in the list only so live mode checks again each minute.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [targets, latitude, longitude, isLocationReady, planningTime, liveTick, lowest, highest]);
};
