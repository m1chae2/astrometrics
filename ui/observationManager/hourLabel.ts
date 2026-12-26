/**
 * @file hourLabel.ts
 * @description Writes the hours of the Weather panel.
 */

/** Writes a whole hour of local time, such as "11 PM". */
export const hourLabel = (moment: number) => new Date(moment).toLocaleTimeString('en-US', { hour: 'numeric' });
