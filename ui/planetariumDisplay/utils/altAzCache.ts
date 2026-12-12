/**
 * @fileoverview Remembers each sky object's altitude and azimuth for one sidereal time.
 *
 * Turning RA/Dec into altitude and azimuth takes several trig calls per object. While the
 * user pans or zooms, the sky has not turned, so the answer for every object is the same
 * as in the last frame. This cache keeps the answers and throws them all away when the
 * sidereal time or the observer latitude changes.
 */

import { getAltAz } from './projectionMath';

/** An object that sits at a fixed RA/Dec, such as a star or a target. */
export interface SkyPositioned {
  ra: number;
  dec: number;
}

/** One remembered answer. The RA/Dec are kept so an object edited in place is not served stale. */
interface AltAzEntry {
  ra: number;
  dec: number;
  alt: number;
  az: number;
}

/**
 * Cache of altitude/azimuth per sky object, valid for one sidereal time and latitude.
 */
export class AltAzCache {
  private lst = Number.NaN;
  private latitude = Number.NaN;
  private entries = new WeakMap<object, AltAzEntry>();

  /**
   * Gives the altitude and azimuth of an object, working it out only when it is not remembered.
   *
   * @param {SkyPositioned} object - The star or target. Its identity is the cache key.
   * @param {number} lst - Local sidereal time, in degrees.
   * @param {number} latitude - Observer latitude, in degrees.
   * @returns {{ alt: number; az: number }} Altitude and azimuth, in degrees.
   */
  lookup(object: SkyPositioned, lst: number, latitude: number): { alt: number; az: number } {
    if (lst !== this.lst || latitude !== this.latitude) {
      this.entries = new WeakMap();
      this.lst = lst;
      this.latitude = latitude;
    }
    const entry = this.entries.get(object);
    if (entry && entry.ra === object.ra && entry.dec === object.dec) return entry;
    const { alt, az } = getAltAz(object.ra, object.dec, lst, latitude);
    const created = { ra: object.ra, dec: object.dec, alt, az };
    this.entries.set(object, created);
    return created;
  }
}
