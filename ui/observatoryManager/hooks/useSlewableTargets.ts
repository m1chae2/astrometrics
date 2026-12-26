/**
 * @file useSlewableTargets.ts
 * @description Leaves out of the Slew to Target list the targets the mount would refuse now: those under the
 * lowest altitude of the active telescope (the horizon when it has no limits) or over its highest. The same
 * check as the Planetarium's target list works it out, again each minute.
 */

import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import type { PopoverSelectOption } from '../../common/components/PopoverSelect';
import { callBackend } from '../../common/services/backendApi';
import { useObserverLocation } from '../../planetariumDisplay/hooks/useObserverLocation';
import { usePlanetariumTargets } from '../../planetariumDisplay/hooks/usePlanetariumTargets';
import { normalizeTargetName, useTargetsBelowHorizon } from '../../planetariumDisplay/hooks/useTargetsBelowHorizon';
import { ACTIVE_TELESCOPE_QUERY_KEY } from '../panels/LimitSettings';
import type { PickedStar } from './usePickedStar';

/** The app never moves a telescope under this altitude, whatever its limits say, in degrees. */
const LEAST_ALTITUDE_DEG = 2;

/** These move across the sky, so a stored position says nothing about where they are now. */
const MOVING_BODIES = new Set(['sun', 'moon', 'mercury', 'venus', 'mars', 'jupiter', 'saturn', 'uranus', 'neptune']);

/**
 * Keeps the choices the mount would take now. A target whose position, or a site that, is not known stays.
 * @param options The library's targets as choices.
 * @param star The picked star, if the pick is one; it is judged by its height like a target.
 * @return The choices that stay.
 */
export function useSlewableTargets(options: PopoverSelectOption[], star: PickedStar | null = null): PopoverSelectOption[] {
    const { targets: libraryTargets } = usePlanetariumTargets();
    const targets = useMemo(() => (star ? [...libraryTargets, star] : libraryTargets), [libraryTargets, star]);
    const { location, loading } = useObserverLocation();
    const { data: telescope } = useQuery({
        queryKey: ACTIVE_TELESCOPE_QUERY_KEY,
        queryFn: () => callBackend('observatory:get_active_telescope', {}),
        retry: false,
    });
    const limits = telescope?.altitude_limits_enabled ? telescope : null;
    const lowest = Math.max(LEAST_ALTITUDE_DEG, limits?.min_altitude_deg ?? LEAST_ALTITUDE_DEG);
    const check = useTargetsBelowHorizon(targets, location, !loading, null, lowest, limits?.max_altitude_deg ?? 90);
    return useMemo(() => (check === null ? options : options.filter((option) => {
        const key = normalizeTargetName(option.id);
        return MOVING_BODIES.has(key) || !check.belowHorizon.has(key);
    })), [options, check]);
}
