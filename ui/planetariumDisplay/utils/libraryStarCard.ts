/**
 * @module libraryStarCard
 * @fileoverview Fills in a star handed to the Planetarium (from the Astronomy
 * Manager's "Locate in Planetarium") from its library record, so its card
 * shows the same name, magnitude and spectral type as a pick from the star
 * list.
 */

import { callBackend } from '../../common/services/backendApi';
import { PlanetariumSource } from '../../common/types/planetariumTypes';
import { formatStarListLabel } from '../../common/utils/starDisplayFormat';

/** The fields of a library summary row this reads. */
interface LibraryStarRow {
  id?: string;
  name?: string;
  ra?: number | null;
  dec?: number | null;
  magnitude?: number | null;
  has_catalog_magnitude?: boolean;
  spectral_type?: string;
  has_spectra?: boolean;
  has_photometry?: boolean;
}

/**
 * Looks the star up in the library by its id and returns it with the card
 * fields a star-list row carries. A star the library does not hold, or a
 * failed lookup, gives back the star as it was handed over.
 *
 * @param {PlanetariumSource} source The star as handed over (id, name, position and data flags).
 * @param {AbortSignal} [signal] Cancels the lookup.
 * @returns {Promise<PlanetariumSource>} The star with its library name, magnitude and spectral type.
 */
export async function completeStarFromLibrary(source: PlanetariumSource, signal?: AbortSignal): Promise<PlanetariumSource> {
  try {
    const rows = await callBackend(
      'astronomy:list',
      { search: source.id, limit: 20 },
      { signal, silent: true },
    ) as unknown as LibraryStarRow[] | null;
    const row = (rows ?? []).find((candidate) => candidate.id === source.id);
    if (!row) return source;
    return {
      ...source,
      name: formatStarListLabel(row.name || row.id || source.name),
      ra: typeof row.ra === 'number' ? row.ra : source.ra,
      dec: typeof row.dec === 'number' ? row.dec : source.dec,
      magnitude: row.magnitude ?? undefined,
      has_catalog_magnitude: row.has_catalog_magnitude,
      spectral_type: row.spectral_type || undefined,
      has_spectra: !!row.has_spectra,
      has_photometry: !!row.has_photometry,
      type: 'star',
    };
  } catch {
    // The card then shows what the hand-off carried; the lookup is only an improvement.
    return source;
  }
}

/**
 * Reads the full spectral type our own spectrum gave a star (such as "Be"), for the info card. The lists
 * keep only the class letter.
 *
 * @param {string} starId The star's id.
 * @param {AbortSignal} [signal] Cancels the lookup.
 * @returns {Promise<string | undefined>} The type, or undefined when the star has none or the lookup fails.
 */
export async function readMeasuredSpectralType(starId: string, signal?: AbortSignal): Promise<string | undefined> {
  try {
    const star = await callBackend('astronomy:get', { star_id: starId }, { signal, silent: true });
    const measured = star?.spectroscopy?.self_determined_spectral_type;
    return measured && measured !== 'Unknown' ? measured : undefined;
  } catch {
    return undefined;
  }
}

/**
 * Reads which library targets a star belongs to.
 *
 * @param {string} starId The star's id.
 * @returns {Promise<string[] | undefined>} The targets' ids, empty for a star the library does not hold, or
 *   undefined when the read failed.
 */
export async function readStarTargets(starId: string): Promise<string[] | undefined> {
  try {
    const star = await callBackend('astronomy:get', { star_id: starId }, { silent: true });
    if (!star) return [];
    return Array.isArray(star.target_ids) ? star.target_ids : undefined;
  } catch {
    return undefined;
  }
}
