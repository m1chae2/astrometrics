"""Computes how much the air bends starlight toward the zenith.

Air bends a ray of starlight so that the star looks higher in the sky than it
is. The zenith is the point straight overhead. Blue light bends more than red
light, so a star's blue image sits slightly closer to the zenith than its red
image. This is atmospheric differential refraction (DAR, "differential"
because only the difference between wavelengths matters here). The size of
the effect grows with the tangent of the zenith distance (the angle between
the star and the zenith).

This module gives the refraction at one wavelength. It has two parts:

1. The refraction, from `erfa.refco` (ERFA, the astronomy routines that
   Astropy uses). For the air's pressure, temperature and humidity and one
   wavelength it gives the two constants of `R = A tan(z) + B tan^3(z)`, where
   `z` is the zenith distance of the star as the telescope sees it. The
   formula is refused below an altitude of 20 degrees
   (`MINIMUM_ALTITUDE_DEGREES`).
2. The conditions of the air (`AtmosphericConditions`). They come from the
   config when it gives them. Otherwise they come from the standard
   atmosphere scaled to the site's elevation, and the result records which.

Sources
-------
* Filippenko, A. V. 1982, PASP 94, 715, "The Importance of Atmospheric
  Differential Refraction in Spectrophotometry". It tabulates the refraction
  relative to 5000 A. The test of this module uses the value quoted from it by
  Massey and Hanson (arXiv:1010.5270): 0.71 arcsec between 5000 A and 4000 A at
  airmass 1.5, for a pressure of 600 mm Hg, 7 degrees Celsius and a water vapor
  pressure of 8 mm Hg.
* U.S. Standard Atmosphere 1976 (the troposphere formulas for the standard
  pressure and temperature at a given height).
"""

import math
from dataclasses import dataclass
from typing import Any

import erfa
import numpy as np

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)

# A single number or an array of them.
Numeric = float | np.ndarray

# The section of the config that holds the site, and the three optional keys
# this module reads from it next to ``latitude``, ``longitude`` and
# ``elevation``.
LOCATION_SECTION = "Observatory.Location"
PRESSURE_KEY = "pressure_hpa"
TEMPERATURE_KEY = "temperature_c"
HUMIDITY_KEY = "relative_humidity_pct"

# The lowest altitude, in degrees above the horizon, at which the refraction
# formula is used. Below it the pipeline records that DAR was not computed.
# This is a design choice (a common rule of thumb), not a measurement.
MINIMUM_ALTITUDE_DEGREES = TunedParameter(
    name="spectroscopy.minimum_altitude_degrees",
    default=20.0,
    unit="degrees",
    description="The lowest altitude at which the refraction formula is used.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D06",
)

# The wavelength range the refraction is given for, in Angstroms.
MINIMUM_WAVELENGTH_ANGSTROM = 3000.0
MAXIMUM_WAVELENGTH_ANGSTROM = 16900.0

# The air of the standard atmosphere at sea level.
_STANDARD_PRESSURE_PA = 101325.0
_STANDARD_TEMPERATURE_K = 288.15

# The sources recorded with the conditions of the air.
SOURCE_CONFIG = "config"
SOURCE_STANDARD_ATMOSPHERE = "standard atmosphere scaled to the site elevation"


@dataclass(frozen=True)
class AtmosphericConditions:
    """The state of the air at the telescope.

    Attributes
    ----------
    pressure_hpa : `float`
        Air pressure at the telescope, in hectopascals (1 hPa is 1 mbar).
    temperature_c : `float`
        Air temperature, in degrees Celsius.
    relative_humidity_pct : `float`
        Relative humidity, from 0 to 100. This is the water vapor pressure
        as a percentage of the saturation pressure at this temperature.
    source : `str`
        Where the three numbers came from, for the record. It is
        `SOURCE_CONFIG`, `SOURCE_STANDARD_ATMOSPHERE`, or a sentence that
        names which numbers came from the config.
    """

    pressure_hpa: float
    temperature_c: float
    relative_humidity_pct: float
    source: str


def standard_atmosphere(elevation_m: float) -> AtmosphericConditions:
    """Give the standard atmosphere at a height above sea level.

    The pressure and temperature follow the troposphere of the U.S.
    Standard Atmosphere 1976: 1013.25 hPa and 15 degrees Celsius at sea
    level, with the temperature falling 6.5 degrees per kilometer. The
    standard atmosphere is dry, so the humidity is 0. Moist air changes the
    refraction by less than 1 percent of itself.

    Parameters
    ----------
    elevation_m : `float`
        The height above sea level, in meters.

    Returns
    -------
    conditions : `AtmosphericConditions`
        The pressure, temperature and humidity at that height.
    """
    pressure_pa = _STANDARD_PRESSURE_PA * (1.0 - 2.25577e-5 * elevation_m) ** 5.25588
    temperature_k = _STANDARD_TEMPERATURE_K - 0.0065 * elevation_m
    return AtmosphericConditions(
        pressure_hpa=float(pressure_pa / 100.0),
        temperature_c=float(temperature_k - 273.15),
        relative_humidity_pct=0.0,
        source=SOURCE_STANDARD_ATMOSPHERE,
    )


def _optional_config_number(app_config: Any, key: str) -> float | None:
    """Read one number from the site section of the config.

    Parameters
    ----------
    app_config : `Any`
        The loaded config, offering ``get_value(section, key, fallback)``.
    key : `str`
        The key to read in the ``Observatory.Location`` section.

    Returns
    -------
    value : `float` or `None`
        The number, or `None` when the key is missing or is not a finite
        number.
    """
    raw = app_config.get_value(LOCATION_SECTION, key, None)
    if raw is None:
        return None
    try:
        value = float(raw)
    except TypeError, ValueError:
        return None
    return value if math.isfinite(value) else None


def load_atmospheric_conditions(app_config: Any, elevation_m: float) -> AtmosphericConditions:
    """Read the air's conditions from the config, with the standard fallback.

    The config may give ``pressure_hpa``, ``temperature_c`` and
    ``relative_humidity_pct`` in the ``[Observatory.Location]`` section.
    Each one that is missing, not a number, or out of range (a pressure of
    zero or less, a humidity outside 0 to 100) comes from the standard
    atmosphere at `elevation_m` instead.

    Parameters
    ----------
    app_config : `Any`
        The loaded config, offering ``get_value(section, key, fallback)``.
    elevation_m : `float`
        The site's height above sea level, in meters. It sets the standard
        pressure and temperature.

    Returns
    -------
    conditions : `AtmosphericConditions`
        The conditions. Its ``source`` is `SOURCE_CONFIG` when the config
        gave all three numbers, `SOURCE_STANDARD_ATMOSPHERE` when it gave
        none, and a sentence naming both groups otherwise.
    """
    fallback = standard_atmosphere(elevation_m)
    pressure = _optional_config_number(app_config, PRESSURE_KEY)
    temperature = _optional_config_number(app_config, TEMPERATURE_KEY)
    humidity = _optional_config_number(app_config, HUMIDITY_KEY)
    if pressure is not None and pressure <= 0.0:
        pressure = None
    if humidity is not None and not 0.0 <= humidity <= 100.0:
        humidity = None
    from_config = [
        key
        for key, value in ((PRESSURE_KEY, pressure), (TEMPERATURE_KEY, temperature), (HUMIDITY_KEY, humidity))
        if value is not None
    ]
    from_standard = [key for key in (PRESSURE_KEY, TEMPERATURE_KEY, HUMIDITY_KEY) if key not in from_config]
    if not from_config:
        return fallback
    source = (
        SOURCE_CONFIG
        if not from_standard
        else f"config for {', '.join(from_config)}; standard atmosphere for {', '.join(from_standard)}"
    )
    return AtmosphericConditions(
        pressure_hpa=pressure if pressure is not None else fallback.pressure_hpa,
        temperature_c=temperature if temperature is not None else fallback.temperature_c,
        relative_humidity_pct=humidity if humidity is not None else fallback.relative_humidity_pct,
        source=source,
    )


def refraction_arcsec(
    wavelength_angstrom: Numeric, zenith_distance_degrees: float, conditions: AtmosphericConditions
) -> Numeric:
    """Give the refraction of starlight toward the zenith at a wavelength.

    Parameters
    ----------
    wavelength_angstrom : `float` or `numpy.ndarray`
        The wavelength, in Angstroms, within `MINIMUM_WAVELENGTH_ANGSTROM`
        and `MAXIMUM_WAVELENGTH_ANGSTROM`.
    zenith_distance_degrees : `float`
        The apparent zenith distance, in degrees. It must be at most
        ``90 - MINIMUM_ALTITUDE_DEGREES``.
    conditions : `AtmosphericConditions`
        The pressure, temperature and humidity of the air.

    Returns
    -------
    refraction : `float` or `numpy.ndarray`
        How far the star's image at this wavelength sits closer to the
        zenith than the star's true position, in arcseconds.

    Raises
    ------
    ValueError
        The star is lower than `MINIMUM_ALTITUDE_DEGREES` (or below the
        zenith, with a negative distance), a wavelength is out of range, or
        the air has no pressure.
    """
    if not 0.0 <= zenith_distance_degrees <= 90.0 - resolve(MINIMUM_ALTITUDE_DEGREES).value:
        raise ValueError(
            f"Zenith distance {zenith_distance_degrees:.2f} degrees is outside 0 to "
            f"{90.0 - resolve(MINIMUM_ALTITUDE_DEGREES).value:.0f}; the refraction is not given "
            f"below an altitude of {resolve(MINIMUM_ALTITUDE_DEGREES).value:.0f} degrees."
        )
    wavelength = np.asarray(wavelength_angstrom, dtype=float)
    if np.any(wavelength < MINIMUM_WAVELENGTH_ANGSTROM) or np.any(wavelength > MAXIMUM_WAVELENGTH_ANGSTROM):
        raise ValueError(
            f"Wavelength outside {MINIMUM_WAVELENGTH_ANGSTROM:.0f} to "
            f"{MAXIMUM_WAVELENGTH_ANGSTROM:.0f} A, the range the refraction is given for."
        )
    if conditions.pressure_hpa <= 0.0:
        raise ValueError("The air pressure must be above zero.")
    first_constant, second_constant = erfa.refco(
        conditions.pressure_hpa,
        conditions.temperature_c,
        conditions.relative_humidity_pct / 100.0,
        wavelength / 1.0e4,
    )
    tangent = math.tan(math.radians(zenith_distance_degrees))
    refraction = np.degrees(first_constant * tangent + second_constant * tangent**3) * 3600.0
    return float(refraction) if np.ndim(refraction) == 0 else refraction


def differential_refraction_arcsec(
    wavelength_angstrom: Numeric,
    reference_wavelength_angstrom: float,
    zenith_distance_degrees: float,
    conditions: AtmosphericConditions,
) -> Numeric:
    """Give the refraction at a wavelength relative to a reference wavelength.

    Parameters
    ----------
    wavelength_angstrom : `float` or `numpy.ndarray`
        The wavelength, in Angstroms.
    reference_wavelength_angstrom : `float`
        The wavelength to measure from, in Angstroms.
    zenith_distance_degrees : `float`
        The apparent zenith distance, in degrees.
    conditions : `AtmosphericConditions`
        The pressure, temperature and humidity of the air.

    Returns
    -------
    difference : `float` or `numpy.ndarray`
        `R(wavelength) - R(reference)`, in arcseconds. It is positive for a
        wavelength bluer than the reference: that light sits closer to the
        zenith.
    """
    return refraction_arcsec(wavelength_angstrom, zenith_distance_degrees, conditions) - refraction_arcsec(
        reference_wavelength_angstrom, zenith_distance_degrees, conditions
    )
