/**
 * @file pictureLabel.ts
 * @description Names a target's picture in the Image Viewer's picture chooser.
 */
import type { TargetPicture } from '../../common/types/backendTypes';

/**
 * Names a picture by the setup that made it and its colors, such as "ASI533MM 1000 mm · Color".
 *
 * @param picture One entry of the target's picture list.
 * @returns The chooser text. The focal length is left out when it is not known.
 */
export function pictureLabel(picture: Pick<TargetPicture, 'camera' | 'focal_length_mm' | 'kind'>): string {
  const colors = picture.kind === 'color' ? 'Color' : 'Black and white';
  const setup = [
    picture.camera,
    picture.focal_length_mm == null ? '' : `${Math.round(picture.focal_length_mm)} mm`,
  ].filter(Boolean).join(' ');
  return setup ? `${setup} · ${colors}` : colors;
}
