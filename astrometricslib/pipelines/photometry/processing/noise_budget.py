"""Young's scintillation formula, and the fraction-to-magnitude factor.

Turbulence high in the air makes a star twinkle. The variation is a fraction
of the star's light, so it is the same in magnitudes for every star. It does
not depend on the camera. Young's formula, as Dravins and others later wrote
it, is::

    sigma_rel = 0.09 * D**(-2/3) * X**1.75 * exp(-h / 8000) / sqrt(2 t)

with the aperture diameter ``D`` in centimeters, the airmass ``X``, the site
height ``h`` in meters and the exposure time ``t`` in seconds. It is a model,
not a measurement, and the sites it was fitted to scatter around it by tens of
percent. No site-dependent factor is applied (a design estimate).

This module only calculates. It reads no files and no configuration.
"""

import math

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)

__all__ = ["MAGNITUDES_PER_FRACTION", "scintillation_relative_noise"]

# The change of magnitude for a small fractional change of flux:
# 2.5 / ln(10) = 1.0857. A relative noise of 1% is 10.857 millimagnitudes.
MAGNITUDES_PER_FRACTION = 2.5 / math.log(10.0)

# Young's scintillation formula (Young 1967), with the airmass power of 1.75
# that Dravins et al. (1998) measured instead of Young's 1.5. The factor 0.09
# is for the aperture diameter in centimeters, the exposure in seconds and a
# site at sea level. Model-derived, and not tuned on this observatory's
# frames. The factor on it that `scintillation_term` measures was 1.45 on the
# M 57 night of 2026-10-03 with the cloudy frames left out of the fit, and
# 1.94 with them in it.
YOUNG_COEFFICIENT = TunedParameter(
    name="photometry.young_coefficient",
    default=0.09,
    unit="coefficient",
    description=(
        "Coefficient of Young's scintillation formula, for the aperture diameter in centimeters "
        "and the exposure in seconds."
    ),
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.PUBLISHED_CONSTANT,
    register_entry="PHO-17",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 57",),
)
YOUNG_AIRMASS_POWER = TunedParameter(
    name="photometry.young_airmass_power",
    default=1.75,
    unit="power",
    description="Airmass power in the scintillation formula, as Dravins et al. (1998) measured it.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.PUBLISHED_CONSTANT,
    register_entry="PHO-17",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 57",),
)

# The height over which the turbulence thins out, in meters (Young 1967).
SCINTILLATION_SCALE_HEIGHT_M = TunedParameter(
    name="photometry.scintillation_scale_height_m",
    default=8000.0,
    unit="m",
    description="Height over which the turbulence thins out in Young's scintillation formula.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.PUBLISHED_CONSTANT,
    register_entry="PHO-17",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 57",),
)


def scintillation_relative_noise(
    aperture_diameter_mm: float,
    airmass: float,
    exposure_s: float,
    site_elevation_m: float = 0.0,
) -> float:
    """Find the fractional noise from scintillation (Young's formula).

    Parameters
    ----------
    aperture_diameter_mm : `float`
        The diameter of the telescope's aperture, in millimeters.
    airmass : `float`
        The airmass of the observation, 1.0 at the zenith.
    exposure_s : `float`
        The exposure time, in seconds.
    site_elevation_m : `float`, optional
        The site height above sea level, in meters. The default is sea
        level. A real site is higher, which lowers the value by about 12
        percent for each kilometer.

    Returns
    -------
    relative_noise : `float`
        The standard deviation of the star's flux as a fraction of its flux.

    Raises
    ------
    ValueError
        If the diameter, airmass or exposure is not above zero.
    """
    young_coefficient = resolve(YOUNG_COEFFICIENT).value
    young_airmass_power = resolve(YOUNG_AIRMASS_POWER).value
    scintillation_scale_height_m = resolve(SCINTILLATION_SCALE_HEIGHT_M).value
    if aperture_diameter_mm <= 0 or airmass <= 0 or exposure_s <= 0:
        raise ValueError("The aperture, the airmass and the exposure must all be above zero.")
    diameter_cm = aperture_diameter_mm / 10.0
    return (
        young_coefficient
        * diameter_cm ** (-2.0 / 3.0)
        * airmass**young_airmass_power
        * math.exp(-site_elevation_m / scintillation_scale_height_m)
        / math.sqrt(2.0 * exposure_s)
    )
