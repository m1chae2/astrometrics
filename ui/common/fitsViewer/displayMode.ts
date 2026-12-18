/**
 * @file displayMode.ts
 * @description The two ways the FITS viewer can show an image, and the words that describe them.
 */

/**
 * How the viewer draws an image.
 *
 * - `linear`: brightness in proportion to the pixel value, between black and white points set from the sky.
 * - `auto-stretch`: the library's automatic midtone stretch, which brightens faint detail.
 */
export type DisplayMode = 'linear' | 'auto-stretch';

/** What each display mode is called and what it is good for. The descriptions are for the Display control. */
export const DISPLAY_MODE_OPTIONS: ReadonlyArray<{ id: DisplayMode; label: string }> = [
  {
    id: 'linear',
    label: 'Linear',
  },
  {
    id: 'auto-stretch',
    label: 'Auto Stretch',
  },
];

/** The display mode a viewer starts in. */
export const DEFAULT_DISPLAY_MODE: DisplayMode = 'auto-stretch';
