"""Purpose: Give a star the Skiff catalog's type when the library has none.

Description: The scripts that calibrate the classifier against catalog types
(`calibrate_type_probability_temperature.py` and
`calibrate_class_gap_against_snr.py`) compare the measured type with the
star's catalog type. A library whose stars were matched through Gaia only has
no catalog type for most stars. The app reads the offline Skiff list of
published MK types before it asks an outside service, so these scripts may do
the same through `skiff_type_for_star`. It reads the local file only, never
the network, and never changes a star.
"""

import math
from typing import Any

from astrometricslib._internal.drivers.local_catalogs.skiff_types import SkiffCatalog

# A Skiff star counts as the same star when it lies within this many arcseconds
# of the star's position moved back to the year 2000 with its proper motion.
# Skiff positions are J2000; the library's Gaia positions are for 2016. 5
# arcsec holds the proper-motion error left after the shift and the rounding of
# the old catalog's positions, and is far under the spacing of stars bright
# enough to have an MK type.
SKIFF_MATCH_RADIUS_ARCSEC = 5.0

# A Skiff star is rejected when its V magnitude differs from the star's Gaia G
# magnitude by more than this many magnitudes (G and V differ by under a
# magnitude for stars of this color range; two magnitudes guards against a
# faint neighbor with a bright star's type).
SKIFF_MAXIMUM_MAGNITUDE_DIFFERENCE = 2.0


def skiff_type_for_star(star: Any, skiff: SkiffCatalog) -> str:
    """Look up a star's MK type in the local Skiff catalog.

    Used for a star the library holds with no catalog type. Skiff is the
    offline list of published MK types that the app reads before it asks an
    outside service. The star is found by position (moved back to J2000 with
    its proper motion) and checked by magnitude.

    Parameters
    ----------
    star : `StellarObject`
        A library star.
    skiff : `SkiffCatalog`
        The local catalog.

    Returns
    -------
    spectral_type : `str`
        Skiff's chosen type for the nearest star in range, or an empty
        string when there is none.
    """
    catalog = star.catalog
    position = None if catalog is None else catalog.sky
    if position is None:
        return ""
    year = float(position.obstime.jyear) if position.obstime is not None else 2016.0
    years = 2000.0 - year
    try:
        proper_motion_ra = float(position.pm_ra_cosdec.to_value("mas/yr"))
        proper_motion_dec = float(position.pm_dec.to_value("mas/yr"))
    except AttributeError, TypeError, ValueError:
        proper_motion_ra = proper_motion_dec = 0.0
    if not (math.isfinite(proper_motion_ra) and math.isfinite(proper_motion_dec)):
        proper_motion_ra = proper_motion_dec = 0.0
    declination = float(position.dec.deg) + proper_motion_dec * years / 3.6e6
    right_ascension = float(position.ra.deg) + proper_motion_ra * years / 3.6e6 / math.cos(
        math.radians(declination)
    )
    for candidate in skiff.cone(right_ascension, declination, SKIFF_MATCH_RADIUS_ARCSEC):
        magnitude = catalog.mag
        if (
            candidate.magnitude is not None
            and magnitude is not None
            and abs(candidate.magnitude - float(magnitude)) > SKIFF_MAXIMUM_MAGNITUDE_DIFFERENCE
        ):
            continue
        if candidate.spectral_type:
            return candidate.spectral_type
    return ""
