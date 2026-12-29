/**
 * @module detectedGalaxies
 * @fileoverview Turns the galaxies that astrometry saw on the library's stacks into the markers
 * the Planetarium draws.
 *
 * Each galaxy becomes a target-shaped record (position, axes and position angle), so the same
 * marker and label code that draws a library target draws it, in the FITS viewer's galaxy style.
 * A galaxy that is already a library target, or sits on one, is left out so it is not drawn twice;
 * `withDetectedGalaxyShapes` instead gives that target the galaxy's real shape.
 */

import type { DetectedFieldObject, PlanetariumTarget } from '../../common/types/planetariumTypes';

/** The start of a detected galaxy's id, so it cannot be mistaken for a library target's id. */
export const DETECTED_GALAXY_ID_PREFIX = 'detected:';

/**
 * The widest view, in degrees across, at which the detected galaxies are outlined. It is the same
 * order as the view at which a stack's picture is drawn at full size (three times the picture's
 * span, about 4.5 degrees for a typical stack), so a galaxy appears about when its image does.
 */
export const DETECTED_GALAXY_MAX_FOV_DEG = 5;

/**
 * The widest view, in degrees across, at which the galaxy names are drawn. Narrower than the
 * outline view, so the names do not pile up where the outlines are only small marks.
 */
export const DETECTED_GALAXY_LABEL_MAX_FOV_DEG = 2.5;

/**
 * A galaxy whose true outline has at least this half-length on screen, in pixels, is named at
 * any zoom where it is outlined, because a large outline leaves room for its name. Smaller
 * outlines are drawn at the smallest marker size (the small ring's radius) and named only in
 * the closer view.
 */
export const DETECTED_GALAXY_LABEL_MIN_SEMI_MAJOR_PX = 6;

/**
 * Reduces a name to letters and digits in lower case, so "NGC  7331" and "ngc 7331" match.
 *
 * @param {string} name A target or object name.
 * @returns {string} The reduced name.
 */
function nameKey(name: string): string {
  return name.toLowerCase().replace(/[^a-z0-9]/g, '');
}

/**
 * Tells whether a galaxy is a library target: it has the same name, or its center lies within
 * half its major axis of the target's position.
 *
 * @param {DetectedFieldObject} galaxy The detected galaxy.
 * @param {PlanetariumTarget} target The library target.
 * @returns {boolean} True when the target stands for the galaxy.
 */
function isSameObject(galaxy: DetectedFieldObject, target: PlanetariumTarget): boolean {
  const names = new Set([nameKey(galaxy.name), nameKey(galaxy.simbad_id)]);
  if (names.has(nameKey(target.id)) || (target.common_name && names.has(nameKey(target.common_name)))) return true;
  const reachDeg = galaxy.major_axis_arcmin / 120;
  const cosDec = Math.cos((galaxy.dec * Math.PI) / 180);
  let deltaRa = Math.abs(target.ra - galaxy.ra);
  if (deltaRa > 180) deltaRa = 360 - deltaRa;
  return Math.hypot(deltaRa * cosDec, target.dec - galaxy.dec) <= reachDeg;
}

/**
 * Gives the library targets that are detected galaxies the galaxy's real shape (its axes and
 * sky position angle), so the map draws each as the galaxy's ellipse instead of a round marker.
 * The target keeps its id and name, so it stays clickable and keeps its label. A target with no
 * matching galaxy, or whose galaxy has only an assumed shape, is returned as it is, and so is one
 * that already has a full shape.
 *
 * @param {PlanetariumTarget[]} targets The targets to draw.
 * @param {DetectedFieldObject[]} objects What `planetarium:get_detected_field_objects` listed.
 * @returns {PlanetariumTarget[]} The targets, some with the galaxy's shape.
 */
export function withDetectedGalaxyShapes(
  targets: PlanetariumTarget[],
  objects: DetectedFieldObject[],
): PlanetariumTarget[] {
  const galaxies = objects.filter((object) => (
    object.kind === 'galaxy' && !object.shape_assumed && object.position_angle_deg !== null
  ));
  if (galaxies.length === 0) return targets;
  return targets.map((target) => {
    // The library's own shape of the target is the same one the Image Processing overlay draws.
    if (target.minor_axis_arcmin && typeof target.position_angle_deg === 'number') return target;
    const galaxy = galaxies.find((candidate) => isSameObject(candidate, target));
    if (!galaxy) return target;
    return {
      ...target,
      major_axis_arcmin: galaxy.major_axis_arcmin,
      minor_axis_arcmin: galaxy.minor_axis_arcmin,
      position_angle_deg: galaxy.position_angle_deg,
    };
  });
}

/**
 * Lists the detected galaxies to draw as target-shaped records.
 *
 * Nebulae and groups are not drawn (a group's members are galaxies of their own), and a galaxy
 * that is a library target is left to that target's marker.
 *
 * @param {DetectedFieldObject[]} objects What `planetarium:get_detected_field_objects` listed.
 * @param {PlanetariumTarget[]} libraryTargets The library targets.
 * @returns {PlanetariumTarget[]} One record per galaxy, with an id that starts with
 *   {@link DETECTED_GALAXY_ID_PREFIX}.
 */
export function detectedGalaxyMarkers(
  objects: DetectedFieldObject[],
  libraryTargets: PlanetariumTarget[],
): PlanetariumTarget[] {
  return objects
    .filter((object) => object.kind === 'galaxy' && !libraryTargets.some((target) => isSameObject(object, target)))
    .map((galaxy) => ({
      id: `${DETECTED_GALAXY_ID_PREFIX}${galaxy.simbad_id || galaxy.name}`,
      common_name: galaxy.name,
      ra: galaxy.ra,
      dec: galaxy.dec,
      major_axis_arcmin: galaxy.major_axis_arcmin,
      minor_axis_arcmin: galaxy.shape_assumed || galaxy.position_angle_deg === null ? null : galaxy.minor_axis_arcmin,
      position_angle_deg: galaxy.shape_assumed ? null : galaxy.position_angle_deg,
    }));
}

/**
 * Decides what the map draws from the detected galaxies. A library target that is a detected
 * galaxy always gets the galaxy's real shape. The other detected galaxies are outlined only while
 * the Galaxies chip is on.
 *
 * @param {DetectedFieldObject[]} objects What `planetarium:get_detected_field_objects` listed.
 * @param {PlanetariumTarget[]} libraryTargets The library targets.
 * @param {PlanetariumTarget[]} visibleTargets The targets the map draws.
 * @param {boolean} isChipOn Whether the Galaxies chip is on.
 * @returns {{ detectedGalaxies: PlanetariumTarget[], mapTargets: PlanetariumTarget[] }} The
 *   outlines of the galaxies that are not targets (empty with the chip off), and the targets with
 *   their real shapes.
 */
export function detectedGalaxyLayers(
  objects: DetectedFieldObject[],
  libraryTargets: PlanetariumTarget[],
  visibleTargets: PlanetariumTarget[],
  isChipOn: boolean,
): { detectedGalaxies: PlanetariumTarget[]; mapTargets: PlanetariumTarget[] } {
  return {
    detectedGalaxies: isChipOn ? detectedGalaxyMarkers(objects, libraryTargets) : [],
    mapTargets: withDetectedGalaxyShapes(visibleTargets, objects),
  };
}
