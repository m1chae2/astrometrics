/**
 * @file useIsGuiding.ts
 * @description Whether the guider is at work now, whoever started it. The guiding buttons follow it. It
 * comes from the state the backend pushes, so nothing is asked here.
 */

import { useOptionalAstrometrics } from '../../common/context/AstrometricsContext';
import { isGuidingState } from '../../common/utils/guidingState';

/**
 * Reads whether the guider guides.
 * @return True while it does.
 */
export function useIsGuiding(): boolean {
    return isGuidingState(useOptionalAstrometrics()?.telescope?.guiding_state);
}
