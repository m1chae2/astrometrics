/**
 * @file planItem.ts
 * @description The type of one line of an imaging plan.
 */

export interface PlanItem {
    id: string;
    type: string;
    count: number;
    /** The exposure of one frame, in seconds. */
    exposure_s: number;
    filter: string;
    /** The wait between frames, in seconds. */
    delay_s: number;
    coordinates?: {
        ra: number;
        dec: number;
    };
    dither?: {
        enabled: boolean;
        everyN: number;
        pixels: number;
    };
    name?: string;
}
