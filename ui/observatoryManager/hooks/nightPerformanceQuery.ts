/**
 * Description: The one read of how the equipment did on a night (`performance:get`).
 * The guiding summary and the Alignment tab show parts of the same answer, so they share its key
 * and the backend is asked once.
 */

import { queryOptions } from '@tanstack/react-query';
import { callBackend } from '../../common/services/backendApi';
import { qualityQueryKeys } from '../../common/queries/qualityQueryKeys';

/**
 * Gives the key and the read of one night.
 *
 * @param nightId The night, such as "2026-11-04".
 * @returns The query options.
 */
export function nightPerformanceQuery(nightId: string) {
    return queryOptions({
        queryKey: qualityQueryKeys.nightPerformance(nightId),
        queryFn: () => callBackend('performance:get', { night: nightId }),
        retry: false,
    });
}
