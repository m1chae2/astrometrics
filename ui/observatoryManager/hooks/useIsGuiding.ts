/**
 * @file useIsGuiding.ts
 * @description Whether the guider guides now, whoever started it. The guiding buttons follow it.
 */

import { useQuery } from '@tanstack/react-query';
import { useIsDisplayActive } from '../../common/context/DisplayActiveContext';
import { useWindowVisible } from '../../common/hooks/useWindowVisible';
import { fetchGuidingStatus } from '../../common/services/telescope/guidingService';

/** How often the guider is asked while the screen is shown, in milliseconds. */
const GUIDING_POLL_INTERVAL_MS = 3000;

/**
 * Asks the guider whether it guides.
 * @return True while it does.
 */
export function useIsGuiding(): boolean {
    const displayActive = useIsDisplayActive();
    const windowVisible = useWindowVisible();
    const isActive = displayActive && windowVisible;
    const { data = false } = useQuery({
        queryKey: ['isGuiding'],
        queryFn: async () => (await fetchGuidingStatus())['is_guiding'] === true,
        enabled: isActive,
        refetchInterval: isActive ? GUIDING_POLL_INTERVAL_MS : false,
    });
    return data;
}
