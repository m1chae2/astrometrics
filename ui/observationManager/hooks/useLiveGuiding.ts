/**
 * @file useLiveGuiding.ts
 * @description Data hook for the guiding on the card of the observation being taken: the total error now and
 * the backend's judgment of it, both sent with the telescope status.
 */
import { useAstrometrics } from '../../common/context/AstrometricsContext';
import type { GuidingNow } from '../observationModel';

/**
 * Reads how the guiding is now.
 * @param isImaging True while an observation is being taken.
 * @return The guiding, or null when nothing guides.
 */
export const useLiveGuiding = (isImaging: boolean): GuidingNow | null => {
    const { telescope } = useAstrometrics();
    const errorArcsec = telescope?.guidingRmsTotal ?? null;
    if (!isImaging || errorArcsec === null) return null;
    return { errorArcsec, level: telescope.guidingLevel ?? null };
};
