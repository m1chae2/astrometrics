/**
 * @file useDisplayEnabled.ts
 * @description Reports whether a display (such as the Observation Manager) is turned on in
 * Settings, from the same flags the display menu uses. Buttons that hand work to another
 * display use it to hide themselves when that display is turned off.
 */

import { isDisplayEnabled } from '../constants/displayFlags';
import { useOptionalAstrometrics } from '../context/AstrometricsContext';

/**
 * Tell whether a display is turned on in Settings.
 *
 * A display counts as on until the settings have loaded, and outside the app's provider.
 *
 * @param mode The display name, for example 'Observation Manager'.
 * @returns True when the display is on.
 */
export const useDisplayEnabled = (mode: string): boolean => {
  const context = useOptionalAstrometrics();
  return isDisplayEnabled(context?.config ?? {}, mode);
};
