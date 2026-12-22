"""Finds the dots of the stars a run did not place on a spectral image.

A star's undispersed dot can lie on another star's trail, where it looks like
an emission line. `other_dot_samples` blanks the samples under the dots of the
stars the run placed. That list has two gaps. The library keeps only the
brightest stars of a field, and a star with no usable trail of its own (one
that runs off the picture, for example) is left out by the placement. Real
case (Gaia DR3 427363333447612544, G 11.75, on the trail of BD+60 114): both
gaps applied, and its dot was read as H-alpha emission.

This module fills the gaps from the offline Gaia tiles that astrometry already
uses. Each star goes through the run's own sky map. Its light is worked out
from its magnitude, not read from the picture, because on a trail the picture
also holds the trail's light. So a bright spot on a trail with no star there,
such as a real emission line, never becomes a dot. The step from magnitude to
light is measured on the dots the run did place: they agree to 0.10 to 0.17
magnitudes (Navi, 2026-12-21).

Only a star's position and magnitude are read, never its spectral type.
Nothing is downloaded.
"""

import logging
from typing import Any

import numpy as np
from scipy.spatial import cKDTree

from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.astrometry.processing.gaia_field_stars import (
    load_field_gaia_stars,
    tiles_under_image,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_wing_correction import zero_order_flux
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration import (
    _MINIMUM_OFFSET_PAIR_COUNT,
    _RESOLVED_PAIR_MINIMUM_SEPARATION_PX,
)

logger = logging.getLogger(__name__)

# The faintest star whose dot is listed. On the saved spectra of Navi, Schedar
# and M 57 the dot of a star of G 14 to 15 held 5.4 times the noise of the
# samples it touched, and one of G 15 to 16 only 1.9 times, too little to pass
# for a line (2026-12-21). The runner's reference stars have the same limit.
UNLISTED_DOT_FAINT_LIMIT_G = TunedParameter(
    name="spectroscopy.unlisted_dot_faint_limit_g",
    default=15.0,
    unit="mag",
    description="The faintest star whose dot is looked for on the other stars' trails.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="SPE-D45",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 57", "Navi", "Schedar"),
)


def find_unlisted_dots(
    image_data: np.ndarray,
    sky_map: Any | None,
    placed_positions: list[tuple[float, float]],
) -> list[tuple[float, float, float]]:
    """List the dots of the Gaia stars that the run did not place.

    Parameters
    ----------
    image_data : `numpy.ndarray`
        The spectral image.
    sky_map : `astropy.wcs.WCS` or `None`
        The sky map the run's stars were placed with.
    placed_positions : `list` [`tuple` [`float`, `float`]]
        The ``(x, y)`` of every dot the run placed.

    Returns
    -------
    dots : `list` [`tuple`]
        The ``(x, y, flux)`` of each dot: where the sky map puts the star and
        the light its magnitude predicts, in the units of `zero_order_flux`.
        Empty with no sky map, no Gaia stars, or too few placed stars to
        measure the step from magnitude to light.
    """
    if sky_map is None or not placed_positions:
        return []
    faint_limit_g = float(resolve(UNLISTED_DOT_FAINT_LIMIT_G).value)
    height, width = image_data.shape[-2:]
    field = load_field_gaia_stars(
        get_configuration(), tiles_under_image(sky_map, width, height), faint_limit_g, None
    )
    if field.missing_tiles:
        logger.info(
            "%d of %d Gaia tiles are not stored, so other stars' dots there may stay on the spectra.",
            len(field.missing_tiles),
            len(field.tiles),
        )
    if field.table is None:
        return []
    x, y = sky_map.all_world2pix(np.asarray(field.table["ra"]), np.asarray(field.table["dec"]), 0)
    magnitude = np.asarray(field.table["phot_g_mean_mag"], dtype=float)
    is_usable = np.isfinite(magnitude) & (x >= 0) & (x < width) & (y >= 0) & (y < height)
    if not is_usable.any():
        return []
    positions, magnitude = np.column_stack((x, y))[is_usable], magnitude[is_usable]

    # Two stars closer than this are one dot (the placement's own rule).
    same_dot_px = float(resolve(_RESOLVED_PAIR_MINIMUM_SEPARATION_PX).value)
    placed = np.asarray(placed_positions, dtype=float)
    distance_px, nearest = cKDTree(positions).query(placed)
    placed_flux = np.array([zero_order_flux(image_data, row, column) for column, row in placed])
    is_matched = (distance_px < same_dot_px) & (placed_flux > 0)
    if int(is_matched.sum()) < int(resolve(_MINIMUM_OFFSET_PAIR_COUNT).value):
        return []
    zero_point = float(np.median(2.5 * np.log10(placed_flux[is_matched]) + magnitude[nearest[is_matched]]))

    is_unlisted = cKDTree(placed).query(positions)[0] >= same_dot_px
    flux = 10.0 ** (0.4 * (zero_point - magnitude))
    logger.info(
        "%d Gaia stars to magnitude %.1f on the image have a dot the run did not place.",
        int(is_unlisted.sum()),
        faint_limit_g,
    )
    return [
        (float(column), float(row), float(light))
        for (column, row), light in zip(positions[is_unlisted], flux[is_unlisted], strict=True)
    ]
