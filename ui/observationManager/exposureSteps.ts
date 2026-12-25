/**
 * @file exposureSteps.ts
 * @description The exposure lengths the Image Planner's arrows go through, in seconds. Keeping to a few
 * lengths also lets the same dark frames serve again.
 */
export const EXPOSURE_STEPS_S = [0.1, 0.2, 0.5, 1, 2, 3, 5, 10, 15, 20, 30, 60, 90, 120, 180, 300, 600] as const;
