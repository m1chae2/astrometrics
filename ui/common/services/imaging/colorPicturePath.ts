/**
 * @file colorPicturePath.ts
 * @description Names the color picture the Image Viewer can show as a FITS file.
 */

/**
 * Tells whether a path names a color picture saved as FITS (`<stack>_color_preview.fits`: three
 * planes, already stretched). The backend measures stars on that file when it is on screen.
 *
 * @param path A picture path.
 * @returns True when the path names a color picture FITS file.
 */
export function isColorPreviewFitsPath(path: string | null | undefined): path is string {
    return Boolean(path) && /_color_preview\.fits?$/i.test(path as string);
}
