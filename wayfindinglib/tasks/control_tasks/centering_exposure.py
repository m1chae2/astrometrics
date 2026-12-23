"""Purpose: Choose the centering exposure from the equipment's measurements.

Description: A plate solve needs enough stars in the frame, and how many stars
a frame shows depends on its exposure. A frame that is too short shows too few
stars and every solve fails. This module works out the shortest exposure that
shows enough catalog stars, from numbers the equipment measured for itself.

The steps are:

1. Read what the library measured for the active telescope and camera: the
   Gaia G zero point and the star width of recent frames, and the camera's
   gain and read noise from its profile.
2. Predict the sky background for the pointing and the time
   (`sky_rate_tasks.get_sky_rate_prediction`).
3. For each exposure on a short ladder, find the faintest star that is still
   detected (`limiting_magnitude`), and count the Gaia stars that bright in
   the field.
4. Take the shortest exposure whose count reaches the target. If the longest
   one still falls short, use it and say so.

If any input is missing, the fixed ``alignment_exposure_s`` setting is
used, and the result says which input was missing. Nothing here writes or
moves anything.

The model is a point-source signal-to-noise ratio (Howell, *Handbook of
CCD Astronomy*, 2nd ed., eq. 3.1) with the aperture replaced by the
noise-equivalent area of the star detector's matched filter.
"""

from __future__ import annotations

import logging
import math
import sqlite3
import statistics
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from astrometricslib import CaptureSetting, SkyPosition
from astrometricslib.exceptions import AstrometricsError, ConfigurationError
from astrometricslib.parameters import (
    EquipmentKind,
    EvidenceStatus,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from astrometricslib.reports import QualityMeasurement
from wayfindinglib.analytics.camera_profiles import profile_for_name
from wayfindinglib.analytics.capture_history import equipment_spellings, normalize_name
from wayfindinglib.analytics.result_quality.frame_observations import equipment_key
from wayfindinglib.analytics.star_definitions import (
    EARLIER_STAR_DEFINITION,
    STAR_WIDTH_ARCSEC_METRIC,
    definition_with_enough,
    with_pixel_blur,
)
from wayfindinglib.data_access.equipment_catalog_reader import get_equipment_catalog
from wayfindinglib.models.session.centering_exposure import CenteringExposure, CenteringExposureTrial
from wayfindinglib.tasks.control_tasks import sky_rate_tasks

if TYPE_CHECKING:
    from astrometricslib.arguments import TimeInput
    from wayfindinglib.api.observatory.context import ControlContext

__all__ = [
    "choose_centering_exposure",
    "choose_exposure",
    "limiting_magnitude",
    "point_source_signal_to_noise",
    "predict_star_counts",
]

logger = logging.getLogger(__name__)

ZERO_POINT_METRIC = "photometry.catalog_zero_point_gaia_g_mag"
"""The per-frame Gaia G zero point. Its convention (the estimator text of the
metric) is ``m + 2.5 log10(flux in ADU per second)`` for a star of magnitude
``m``, so a star of magnitude ``m`` gives ``10**(0.4 * (zero_point - m))`` ADU
per second. Gaia G is the band of the star catalog used for the count."""

EXPOSURE_LADDER_SECONDS = TunedParameter(
    name="wayfinding.centering_exposure.exposure_ladder_seconds",
    default=(1.0, 2.0, 3.0, 5.0, 8.0, 12.0, 20.0, 30.0),
    unit="seconds",
    description="The exposures the centering model tries, shortest first.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="WAY-D122",
)
"""The exposures tried, shortest first. The first is 1 s, the exposure
centering used before this model and the shortest worth the settle and
readout time. The steps grow by a factor of 1.5 to 2, which is 0.4 to 0.75
magnitude each (2.5 log10 of the ratio), small enough that the chosen step is
at most one step longer than needed. The last, 30 s, is a trailing limit:
centering is unguided, and at an assumed drift of a few arcseconds over 30 s a
star stays within a few pixels at 1.9 arcsec per pixel (the drift is not yet
measured for this mount). Design estimate."""

TARGET_STAR_COUNT = TunedParameter(
    name="wayfinding.target_star_count",
    default=700,
    unit="stars",
    description="Catalog stars the model expects in the field's inscribed circle at the centering exposure.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="WAY-77",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 13", "M 31", "M 81", "NGC 2403", "M 101"),
)
"""Catalog stars, counted by the model inside the field's largest inscribed
circle, that the exposure should reach. Measured on
real ZWO ASI533MM frames of four fields (M 13, M 31, M 81, NGC 2403), each
made into shorter exposures and solved with Siril from the header position.
Siril solved a copy when the model counted 472 stars or more in the circle
(M 13, whose 254-star copy failed) and every copy it was given down to 206
to 444 on the other three fields, so 472 is the least that solved on all.
A margin of 1.5 gives 708, which is 700. At 472 Siril matched 31 stars, and
cut-down frames solved with 20 to 25 bright stars in the frame, so the count
is far above what the solver strictly needs: the model counts every catalog
star above its limit, while a short frame holds fewer than a count says
(1.3 to 2.6 times fewer for the 5-sigma star finder) and Siril finds fewer
still. The Nikon D5300 frames needed more stars (40 to 100 bright ones in a
cut-down frame); the Nikon has no stored zero point yet, so it uses the fixed
exposure. The old target, 15, was set from the 10 sources the solve-field
driver needed, which Siril's solver does not need."""

DETECTION_SIGNAL_TO_NOISE = TunedParameter(
    name="wayfinding.detection_signal_to_noise",
    default=5.0,
    unit="signal-to-noise ratio",
    description="Signal-to-noise ratio at which the star detector finds a star.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="WAY-D122",
)
"""Signal-to-noise ratio at which the star detector finds a star. It is the
default ``threshold_sigma`` of `SourceDetector`, which the plate solve uses
(`StarIdentifier` builds `SourceDetector()` with defaults)."""

ZERO_POINT_LOOKBACK_DAYS = TunedParameter(
    name="wayfinding.zero_point_lookback_days",
    default=180.0,
    unit="days",
    description="How far back frames count when the zero point and star width are taken.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="WAY-D122",
)
"""How far back frames count. About one observing season: long enough to hold
several nights of a part-time observatory, short enough that a cleaned mirror
or a new filter shows. Design estimate."""

MAXIMUM_FRAMES_USED = TunedParameter(
    name="wayfinding.maximum_frames_used",
    default=300,
    unit="frames",
    description="The most recent frames whose zero point and star width are medians.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="WAY-D122",
)
"""The most recent frames whose zero point and star width are medians. A night
has 20 to 100 frames, so this is a few nights, and the median shrugs off the
cloudy frames among them. Design estimate."""

MINIMUM_FRAMES_USED = TunedParameter(
    name="wayfinding.minimum_frames_used",
    default=5,
    unit="frames",
    description="Fewest frames that make the median trustworthy.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA, EquipmentKind.FILTER_OR_GRATING}),
    register_entry="WAY-D122",
)
"""Fewest frames that make the median trustworthy. With fewer, the fixed
setting is used. Design estimate."""

FWHM_PER_SIGMA = 2.0 * math.sqrt(2.0 * math.log(2.0))
"""Full width at half maximum of a Gaussian, in sigmas (2.3548)."""

ARCSEC_PER_RADIAN = 206264.806
"""Arcseconds in a radian."""

GAIA_G_ZERO_POINT_ELECTRONS_MAG = 25.6874
"""Gaia's own G zero point: a star of magnitude ``G`` gives
``10**(0.4 (25.6874 - G))`` electrons per second in Gaia's telescope (Riello
et al. 2021, Astronomy and Astrophysics 649, A3, the Gaia EDR3 G band)."""

GAIA_COLLECTING_AREA_M2 = 0.7278
"""The light-collecting area of Gaia's telescope, in square meters, for which
`GAIA_G_ZERO_POINT_ELECTRONS_MAG` holds."""

ZERO_POINT_CEILING_MARGIN_MAG = 0.5
"""How far above its physical ceiling a stored zero point may sit before the
calculator refuses it. Half a magnitude covers a gain, an aperture and a
catalog band that differ a little from the ones assumed. Judgment."""


@dataclass(frozen=True)
class SensorAndSky:
    """The numbers that fix a star's signal and noise.

    Attributes
    ----------
    zero_point_mag : `float`
        Gaia G zero point for ADU per second.
    gain_e_per_adu : `float`
        Electrons per ADU.
    read_noise_e : `float`
        Read noise per pixel, in electrons (RMS).
    sky_rate_e_per_s_per_px : `float`
        Sky background, in electrons per second per pixel.
    star_width_px : `float`
        Star full width at half maximum, in pixels.
    """

    zero_point_mag: float
    gain_e_per_adu: float
    read_noise_e: float
    sky_rate_e_per_s_per_px: float
    star_width_px: float

    @property
    def noise_pixels(self) -> float:
        """Give the star's noise-equivalent area, in pixels.

        For a Gaussian star, the matched filter that finds it collects all of
        its light from ``4 pi sigma**2`` pixels' worth of noise.

        Returns
        -------
        area : `float`
            ``4 pi (width / 2.3548)**2``, about ``2.27 width**2``.
        """
        sigma = self.star_width_px / FWHM_PER_SIGMA
        return 4.0 * math.pi * sigma * sigma


def star_electrons(magnitude: float, exposure_s: float, sensor: SensorAndSky) -> float:
    """Give the electrons a star of a magnitude collects in an exposure.

    Parameters
    ----------
    magnitude : `float`
        Gaia G magnitude.
    exposure_s : `float`
        Exposure, in seconds.
    sensor : `SensorAndSky`
        The zero point and the gain.

    Returns
    -------
    electrons : `float`
        ``gain * 10**(0.4 (zero_point - m)) * t``.
    """
    return sensor.gain_e_per_adu * 10.0 ** (0.4 * (sensor.zero_point_mag - magnitude)) * exposure_s


def point_source_signal_to_noise(magnitude: float, exposure_s: float, sensor: SensorAndSky) -> float:
    """Give the signal-to-noise ratio of a star in one exposure.

    ``S / sqrt(S + n (B t + R**2))``: the star's electrons ``S``, its own shot
    noise, and over the ``n`` pixels of the star the sky electrons ``B t`` and
    the squared read noise ``R**2``. Dark current is left out: the camera is
    cooled and a centering frame is short.

    Parameters
    ----------
    magnitude : `float`
        Gaia G magnitude.
    exposure_s : `float`
        Exposure, in seconds.
    sensor : `SensorAndSky`
        The camera, sky and star-width numbers.

    Returns
    -------
    ratio : `float`
        The signal-to-noise ratio. It rises with exposure time.
    """
    signal = star_electrons(magnitude, exposure_s, sensor)
    background = sensor.sky_rate_e_per_s_per_px * exposure_s + sensor.read_noise_e**2
    return signal / math.sqrt(signal + sensor.noise_pixels * background)


def limiting_magnitude(
    exposure_s: float, sensor: SensorAndSky, signal_to_noise: float | None = None
) -> float:
    """Give the faintest magnitude that reaches a signal-to-noise ratio.

    Solves ``S / sqrt(S + n V) = q`` for ``S`` (with ``V = B t + R**2``) as
    ``S = (q**2 + sqrt(q**4 + 4 q**2 n V)) / 2`` and turns ``S`` back into a
    magnitude with the zero point.

    Parameters
    ----------
    exposure_s : `float`
        Exposure, in seconds.
    sensor : `SensorAndSky`
        The camera, sky and star-width numbers.
    signal_to_noise : `float`, optional
        The ratio a star must reach, `DETECTION_SIGNAL_TO_NOISE` when omitted.

    Returns
    -------
    magnitude : `float`
        Gaia G magnitude. It rises with exposure time.
    """
    if signal_to_noise is None:
        signal_to_noise = resolve_parameter(DETECTION_SIGNAL_TO_NOISE).value
    background = sensor.sky_rate_e_per_s_per_px * exposure_s + sensor.read_noise_e**2
    square = signal_to_noise**2
    electrons = (square + math.sqrt(square * square + 4.0 * square * sensor.noise_pixels * background)) / 2.0
    adu_per_second = electrons / sensor.gain_e_per_adu / exposure_s
    return sensor.zero_point_mag - 2.5 * math.log10(adu_per_second)


def choose_exposure(
    sensor: SensorAndSky,
    magnitudes: Sequence[float],
    catalog_limit_magnitude: float | None = None,
    catalog_complete: bool = True,
    target_star_count: int | None = None,
    ladder: Sequence[float] | None = None,
) -> tuple[float, list[CenteringExposureTrial], bool, bool]:
    """Pick the shortest exposure on the ladder that shows enough stars.

    Parameters
    ----------
    sensor : `SensorAndSky`
        The camera, sky and star-width numbers.
    magnitudes : `Sequence` [`float`]
        Gaia G magnitudes of the catalog stars in the field.
    catalog_limit_magnitude : `float`, optional
        Faintest magnitude the catalog holds. Unknown when omitted.
    catalog_complete : `bool`, optional
        Whether the whole sky is downloaded.
    target_star_count : `int`, optional
        Stars the exposure should reach. `TARGET_STAR_COUNT` when omitted.
    ladder : `Sequence` [`float`], optional
        Candidate exposures, shortest first. `EXPOSURE_LADDER_SECONDS` when
        omitted.

    Returns
    -------
    exposure_s : `float`
        The shortest ladder step that reaches the target, else the longest.
    trials : `list` [`CenteringExposureTrial`]
        Every ladder step up to the chosen one, with its limit and count.
    reaches_target : `bool`
        Whether the chosen step reaches the target.
    lower_bound : `bool`
        Whether the catalog is partly downloaded or shallower than the
        chosen step's limiting magnitude, so the count is a lower bound.
    """
    if target_star_count is None:
        target_star_count = resolve_parameter(TARGET_STAR_COUNT).value
    if ladder is None:
        ladder = resolve_parameter(EXPOSURE_LADDER_SECONDS).value
    ordered = sorted(magnitudes)
    trials: list[CenteringExposureTrial] = []
    lower_bound = False
    for exposure in ladder:
        limit = limiting_magnitude(exposure, sensor)
        count = sum(1 for magnitude in ordered if magnitude <= limit)
        trials.append(
            CenteringExposureTrial(exposure_s=exposure, limiting_magnitude=limit, expected_star_count=count)
        )
        lower_bound = not catalog_complete or (
            catalog_limit_magnitude is not None and limit > catalog_limit_magnitude
        )
        if count >= target_star_count:
            return exposure, trials, True, lower_bound
    return ladder[-1], trials, False, lower_bound


def _median_recent(rows: Sequence[QualityMeasurement]) -> tuple[float, int] | None:
    """Take the median value of the newest rows that hold a number.

    Parameters
    ----------
    rows : `Sequence` [`QualityMeasurement`]
        Frame rows of one metric.

    Returns
    -------
    median, count : `tuple` or `None`
        The median of the newest `MAXIMUM_FRAMES_USED` values and how many
        values it used, or `None` when no row holds a number.
    """
    maximum_frames_used = resolve_parameter(MAXIMUM_FRAMES_USED).value
    values = [
        row.value
        for row in sorted(rows, key=lambda item: item.measured_at, reverse=True)
        if row.value is not None and math.isfinite(row.value)
    ][:maximum_frames_used]
    if not values:
        return None
    return statistics.median(values), len(values)


class _MissingInputError(Exception):
    """An input of the calculation is missing; the message says which."""


@dataclass(frozen=True)
class _Equipment:
    """The active telescope and camera, as far as the field needs them.

    Attributes
    ----------
    camera_name, telescope_name : `str`
        The names of the active camera and telescope.
    focal_length_mm, pixel_size_um : `float`
        The telescope's focal length and the camera's pixel pitch.
    width_px, height_px : `int`
        The sensor size, in pixels.
    aperture_mm : `float` or `None`
        The objective's diameter (focal length over focal ratio), or `None`
        when the focal ratio is not set.
    """

    camera_name: str
    telescope_name: str
    focal_length_mm: float
    pixel_size_um: float
    width_px: int
    height_px: int
    aperture_mm: float | None = None


def zero_point_ceiling(aperture_mm: float, gain_e_per_adu: float) -> float:
    """Give the highest zero point a telescope and camera can physically have.

    A perfect system (every photon of the band counted) would give a star of
    Gaia G magnitude ``G`` the electron rate of Gaia's own telescope scaled by
    the area ratio. Any real system gives less, so no true zero point lies
    above this one.

    Parameters
    ----------
    aperture_mm : `float`
        The diameter of the telescope's objective, in millimeters.
    gain_e_per_adu : `float`
        Electrons per ADU.

    Returns
    -------
    ceiling_mag : `float`
        ``25.6874 + 2.5 log10(area / 0.7278 m^2) - 2.5 log10(gain)``, in the
        convention ``m + 2.5 log10(ADU per second)``.
    """
    area = math.pi * (aperture_mm / 2000.0) ** 2
    return (
        GAIA_G_ZERO_POINT_ELECTRONS_MAG
        + 2.5 * math.log10(area / GAIA_COLLECTING_AREA_M2)
        - 2.5 * math.log10(gain_e_per_adu)
    )


def zero_point_above_ceiling(
    stored_mag: float, aperture_mm: float | None, gain_e_per_adu: float
) -> float | None:
    """Say whether a stored zero point is higher than any telescope could give.

    The stored value is used as it is. This only checks it: a value more than
    `ZERO_POINT_CEILING_MARGIN_MAG` above `zero_point_ceiling` cannot be a
    true zero point, so the stored frames were measured wrongly (for example
    with the apertures on the wrong stars).

    Parameters
    ----------
    stored_mag : `float`
        The median stored Gaia G zero point.
    aperture_mm : `float` or `None`
        The objective's diameter. Without it there is no ceiling to check.
    gain_e_per_adu : `float`
        Electrons per ADU.

    Returns
    -------
    ceiling_mag : `float` or `None`
        The ceiling when the stored value lies above it plus the margin,
        otherwise `None`.
    """
    if aperture_mm is None or aperture_mm <= 0.0 or gain_e_per_adu <= 0.0:
        return None
    ceiling = zero_point_ceiling(aperture_mm, gain_e_per_adu)
    return ceiling if stored_mag > ceiling + ZERO_POINT_CEILING_MARGIN_MAG else None


def _active_equipment(context: ControlContext) -> _Equipment:
    """Read the active telescope and camera.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the equipment settings.

    Returns
    -------
    equipment : `_Equipment`
        The names, focal length, pixel size and sensor size.

    Raises
    ------
    _MissingInputError
        If no telescope or no camera is active.
    """
    catalog = get_equipment_catalog(context.config)
    telescope, camera = catalog.active_telescope(), catalog.active_camera()
    if telescope is None or camera is None:
        raise _MissingInputError("no imaging telescope and camera are active")
    return _Equipment(
        camera_name=camera.name,
        telescope_name=telescope.name,
        focal_length_mm=telescope.focal_length_mm,
        pixel_size_um=camera.pixel_size_um,
        width_px=camera.sensor_width_px,
        height_px=camera.sensor_height_px,
        aperture_mm=telescope.aperture_mm,
    )


def _library_rows(
    context: ControlContext, equipment: _Equipment, now: float, filter_name: str | None
) -> tuple[CaptureSetting, list[QualityMeasurement], list[QualityMeasurement]]:
    """Find the recent zero point and star width rows of the active equipment.

    Of the capture settings (filter, gain, offset, binning) of the active
    camera and telescope, the one with the most zero point rows is used, or
    the one of ``filter_name`` when given.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the science library.
    equipment : `_Equipment`
        The active camera and telescope.
    now : `float`
        The time, in seconds since the Unix epoch.
    filter_name : `str` or `None`
        Use only this filter's frames when given.

    Returns
    -------
    setting, zero_point_rows, width_rows : `tuple`
        The chosen setting and its zero point and star width rows.

    Raises
    ------
    _MissingInputError
        If the library has no zero point for the equipment.
    """
    from datetime import UTC, datetime

    astrometrics = context.astrometrics
    since = datetime.fromtimestamp(now - resolve_parameter(ZERO_POINT_LOOKBACK_DAYS).value * 86400.0, UTC)
    settings = {stored.id: stored.setting for stored in astrometrics.quality.records.get_capture_settings()}
    camera_names = equipment_spellings(astrometrics, equipment.camera_name)
    telescope_name = normalize_name(equipment.telescope_name)
    by_key: dict[str, list[QualityMeasurement]] = {}
    chosen: dict[str, CaptureSetting] = {}
    zero_points = astrometrics.quality.records.query(
        metric=ZERO_POINT_METRIC, level="frame", since=since, library_only=True
    )
    widths = astrometrics.quality.records.query(
        metric=STAR_WIDTH_ARCSEC_METRIC, level="frame", since=since, library_only=True
    )
    # The photometry rows carry no capture setting; the frame measurements of
    # the same frame do, so a zero point takes its frame's setting from them.
    setting_by_frame = {
        row.subject.subject_id: row.subject.capture_setting_id
        for row in widths
        if row.subject.capture_setting_id
    }
    for row in zero_points:
        setting_id = row.subject.capture_setting_id or setting_by_frame.get(row.subject.subject_id)
        setting = settings.get(setting_id) if setting_id else None
        if setting is None or normalize_name(setting.camera) not in camera_names:
            continue
        if normalize_name(setting.telescope) != telescope_name:
            continue
        if filter_name is not None and setting.filter_name != filter_name:
            continue
        key = equipment_key(setting)
        by_key.setdefault(key, []).append(row)
        chosen.setdefault(key, setting)
    if not by_key:
        raise _MissingInputError(
            "the library has no recent Gaia G zero point for this telescope and camera "
            "(run photometry on a target imaged with them)"
        )
    key = max(by_key, key=lambda name: len(by_key[name]))
    width_rows = [
        row
        for row in widths
        if (found := settings.get(row.subject.capture_setting_id) if row.subject.capture_setting_id else None)
        is not None
        and equipment_key(found) == key
    ]
    # The widths of one definition only: the present one, or the earlier one
    # while too few frames have been measured since.
    version = definition_with_enough(
        Counter(row.definition_version for row in width_rows),
        int(resolve_parameter(MINIMUM_FRAMES_USED).value),
    )
    return chosen[key], by_key[key], [row for row in width_rows if row.definition_version == version]


def _sensor_numbers(
    context: ControlContext,
    equipment: _Equipment,
    setting: CaptureSetting,
    zero_point_rows: Sequence[QualityMeasurement],
    width_rows: Sequence[QualityMeasurement],
    position: SkyPosition,
    now: float,
) -> tuple[SensorAndSky, dict[str, Any]]:
    """Gather the camera, sky and star-width numbers.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the science library and the sky model.
    equipment : `_Equipment`
        The active camera and telescope.
    setting : `CaptureSetting`
        The capture setting the rows belong to.
    zero_point_rows, width_rows : `Sequence` [`QualityMeasurement`]
        The setting's recent rows.
    position : `SkyPosition`
        The pointing.
    now : `float`
        The time, in seconds since the Unix epoch.

    Returns
    -------
    sensor, facts : `tuple`
        The numbers for the model and a dictionary of the extra facts the
        result reports (pixel scale, frame count and so on).

    Raises
    ------
    _MissingInputError
        If a number is missing.
    """
    minimum_frames_used = resolve_parameter(MINIMUM_FRAMES_USED).value
    zero_point = _median_recent(zero_point_rows)
    if zero_point is None or zero_point[1] < minimum_frames_used:
        raise _MissingInputError(
            f"fewer than {minimum_frames_used} recent frames have a Gaia G zero point for this equipment"
        )
    width = _median_recent(width_rows)
    if width is None:
        raise _MissingInputError("the library has no star width for this equipment")
    binning = setting.binning or 1
    pixel_scale = (
        ARCSEC_PER_RADIAN * equipment.pixel_size_um * 1e-6 * binning / (equipment.focal_length_mm * 1e-3)
    )
    width_arcsec = width[0]
    if width_rows[0].definition_version == EARLIER_STAR_DEFINITION:
        width_arcsec = with_pixel_blur(width_arcsec, pixel_scale)
    profile = profile_for_name(context.astrometrics, setting.camera)
    if profile.is_generic_fallback:
        raise _MissingInputError("the camera has no profile, so its gain and read noise are unknown")
    entry = profile.sensor_noise_for(setting.gain, setting.offset or 0, binning, clipped_at_zero=False)
    if entry is None or entry.gain_e_per_adu is None or entry.read_noise_e is None:
        raise _MissingInputError("the camera profile has no gain and read noise for the capture setting")
    prediction = sky_rate_tasks.get_sky_rate_prediction(
        context, now, position.ra_deg, position.dec_deg, setting.filter_name
    )
    if prediction.sky_rate_e_per_s_per_px is None:
        raise _MissingInputError(f"no sky rate prediction ({prediction.message.strip()})")
    gain = float(entry.gain_e_per_adu.value)
    ceiling = zero_point_above_ceiling(zero_point[0], equipment.aperture_mm, gain)
    if ceiling is not None:
        raise _MissingInputError(
            f"the stored Gaia G zero point, {zero_point[0]:.2f}, lies above the {ceiling:.2f} that this "
            "telescope and camera could physically give, so the frames behind it were measured wrongly "
            "(run photometry again on a target imaged with them)"
        )
    sensor = SensorAndSky(
        zero_point_mag=zero_point[0],
        gain_e_per_adu=gain,
        read_noise_e=float(entry.read_noise_e.value),
        sky_rate_e_per_s_per_px=prediction.sky_rate_e_per_s_per_px,
        star_width_px=width_arcsec / pixel_scale,
    )
    if min(sensor.gain_e_per_adu, sensor.star_width_px) <= 0.0:
        raise _MissingInputError("the gain or the star width is not positive")
    field_radius = min(equipment.width_px, equipment.height_px) / binning * pixel_scale / 2.0 / 3600.0
    return sensor, {
        "pixel_scale_arcsec": pixel_scale,
        "field_radius_deg": field_radius,
        "zero_point_frame_count": zero_point[1],
        "star_width_arcsec": width_arcsec,
        "setting_key": equipment_key(setting),
    }


def _fallback(context: ControlContext, reason: str) -> CenteringExposure:
    """Give the fixed setting as the answer, with the reason.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the ``alignment_exposure_s`` setting.
    reason : `str`
        Which input was missing.

    Returns
    -------
    result : `CenteringExposure`
        The fixed exposure, marked as the fallback.
    """
    exposure = context.correction_config.alignment_exposure_s
    return CenteringExposure(
        exposure_s=exposure,
        source="fallback",
        reason=f"Used the fixed {exposure:g} s setting (alignment_exposure_s) because {reason}.",
        target_star_count=resolve_parameter(TARGET_STAR_COUNT).value,
    )


def _gather_inputs(
    context: ControlContext,
    position: SkyPosition,
    now: float,
    filter_name: str | None,
    find_stars: Callable[..., list[tuple[int, float, float, float]] | None],
    catalog_status: Callable[[Any], dict[str, Any]],
    deepest_exposure: float | None = None,
) -> tuple[SensorAndSky, dict[str, Any], list[tuple[int, float, float, float]], dict[str, Any]]:
    """Read every input of the calculation.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the equipment, the science library and the configuration.
    position : `SkyPosition`
        The pointing.
    now : `float`
        The time, in seconds since the Unix epoch.
    filter_name : `str` or `None`
        Use only this filter's frames when given.
    find_stars : `Callable`
        Looks up the Gaia stars in a circle of sky.
    catalog_status : `Callable`
        Reads how much of the star catalog is installed.
    deepest_exposure : `float`, optional
        The longest exposure that will be asked about, in seconds. Stars are
        read down to its limiting magnitude. The last step of
        `EXPOSURE_LADDER_SECONDS` when omitted.

    Returns
    -------
    sensor, facts, stars, status : `tuple`
        The model's numbers, the extra facts, the catalog stars in the field
        (down to the limit of the longest exposure) and the catalog status.

    Raises
    ------
    _MissingInputError
        If an input is missing; the message says which.
    """
    if deepest_exposure is None:
        deepest_exposure = resolve_parameter(EXPOSURE_LADDER_SECONDS).value[-1]
    equipment = _active_equipment(context)
    setting, zero_point_rows, width_rows = _library_rows(context, equipment, now, filter_name)
    sensor, facts = _sensor_numbers(context, equipment, setting, zero_point_rows, width_rows, position, now)
    status = catalog_status(context.config)
    if not status.get("installed"):
        raise _MissingInputError("the deep star catalog is not installed")
    stars = find_stars(
        context.config,
        position.ra_deg,
        position.dec_deg,
        facts["field_radius_deg"],
        limiting_magnitude(deepest_exposure, sensor),
    )
    if stars is None:
        raise _MissingInputError("the deep star catalog could not be read")
    if not stars and not status.get("complete"):
        # A partly downloaded catalog with no stars here has not covered this
        # part of the sky yet; a count of zero says nothing about the field.
        raise _MissingInputError("the deep star catalog has not been downloaded for this part of the sky yet")
    return sensor, facts, stars, status


def predict_star_counts(
    context: ControlContext,
    position: SkyPosition,
    exposures: Sequence[float],
    epoch_seconds: float | None = None,
    filter_name: str | None = None,
) -> tuple[list[CenteringExposureTrial], dict[str, Any], str | None]:
    """Predict the limiting magnitude and star count of given exposures.

    This is the model of `choose_centering_exposure` asked about exposures
    of the caller's choosing. The validation script uses it to compare the
    prediction with the stars real frames show.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the equipment, the science library and the configuration.
    position : `SkyPosition`
        Where the telescope points, in ICRS (J2000) degrees.
    exposures : `Sequence` [`float`]
        The exposures to predict, in seconds.
    epoch_seconds : `float`, optional
        When the frame was taken, in seconds since the Unix epoch. Now when
        omitted.
    filter_name : `str`, optional
        Use this filter's measurements.

    Returns
    -------
    trials, facts, missing : `tuple`
        One `CenteringExposureTrial` per exposure (counted inside the
        inscribed circle of the field), the extra facts (pixel scale, field
        radius, frame count, star width, setting key) and `None`; or an empty
        list, empty facts and the reason an input was missing.
    """
    from wayfindinglib.drivers.catalog import deep_star_store

    now = time.time() if epoch_seconds is None else epoch_seconds
    try:
        sensor, facts, stars, _ = _gather_inputs(
            context,
            position,
            now,
            filter_name,
            deep_star_store.find_deep_stars,
            deep_star_store.read_catalog_status,
            deepest_exposure=max(exposures),
        )
    except _MissingInputError as missing:
        return [], {}, str(missing)
    magnitudes = sorted(star[3] for star in stars)
    trials = []
    for exposure in exposures:
        limit = limiting_magnitude(exposure, sensor)
        count = sum(1 for magnitude in magnitudes if magnitude <= limit)
        trials.append(
            CenteringExposureTrial(exposure_s=exposure, limiting_magnitude=limit, expected_star_count=count)
        )
    return trials, facts, None


def choose_centering_exposure(
    context: ControlContext,
    position: SkyPosition,
    epoch_seconds: float | None = None,
    filter_name: str | None = None,
    find_stars: Callable[..., list[tuple[int, float, float, float]] | None] | None = None,
    catalog_status: Callable[[Any], dict[str, Any]] | None = None,
) -> CenteringExposure:
    """Choose the centering exposure for a pointing.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the equipment, the science library, the star catalog's
        location and the fixed fallback setting.
    position : `SkyPosition`
        Where the telescope will point, in ICRS (J2000) degrees.
    epoch_seconds : `float`, optional
        When the frame will be taken, in seconds since the Unix epoch. Now
        when omitted.
    filter_name : `str`, optional
        Use this filter's measurements. The filter with the most zero point
        frames when omitted.
    find_stars, catalog_status : `Callable`, optional
        Replacements for the deep-star catalog lookups, for tests.

    Returns
    -------
    result : `CenteringExposure`
        The exposure, whether it was computed or the fallback, the reason and
        the numbers used. A missing input never raises; it gives the
        fallback.
    """
    target_star_count = resolve_parameter(TARGET_STAR_COUNT).value
    from wayfindinglib.drivers.catalog import deep_star_store

    now = time.time() if epoch_seconds is None else epoch_seconds
    try:
        sensor, facts, stars, status = _gather_inputs(
            context,
            position,
            now,
            filter_name,
            find_stars or deep_star_store.find_deep_stars,
            catalog_status or deep_star_store.read_catalog_status,
        )
    except _MissingInputError as missing:
        return _fallback(context, str(missing))
    except (AstrometricsError, ConfigurationError, OSError, ValueError, sqlite3.Error) as error:
        logger.debug("Centering exposure inputs could not be read: %s", error)
        return _fallback(context, f"an input could not be read ({error})")
    catalog_limit = status.get("magnitude_limit")
    exposure, trials, reaches, lower_bound = choose_exposure(
        sensor,
        [star[3] for star in stars],
        catalog_limit_magnitude=catalog_limit,
        catalog_complete=bool(status.get("complete")),
    )
    last = trials[-1]
    reason = (
        f"{exposure:g} s is the shortest exposure expected to show {last.expected_star_count} "
        f"catalog stars (target {target_star_count}), detectable down to "
        f"Gaia G {last.limiting_magnitude:.1f}."
        if reaches
        else f"Even {exposure:g} s is expected to show only {last.expected_star_count} catalog stars "
        f"(target {target_star_count}), so the longest exposure is used and the solve may fail."
    )
    if lower_bound:
        reason += (
            " The star catalog is partly downloaded or shallower than this limit, so the true count is "
            "at least that."
        )
    return CenteringExposure(
        exposure_s=exposure,
        source="computed",
        reason=reason,
        target_star_count=target_star_count,
        limiting_magnitude=last.limiting_magnitude,
        expected_star_count=last.expected_star_count,
        reaches_target=reaches,
        catalog_is_lower_bound=lower_bound,
        catalog_limit_magnitude=catalog_limit,
        zero_point_mag=sensor.zero_point_mag,
        zero_point_frame_count=facts["zero_point_frame_count"],
        star_width_arcsec=facts["star_width_arcsec"],
        sky_rate_e_per_s_per_px=sensor.sky_rate_e_per_s_per_px,
        read_noise_e=sensor.read_noise_e,
        gain_e_per_adu=sensor.gain_e_per_adu,
        pixel_scale_arcsec=facts["pixel_scale_arcsec"],
        field_radius_deg=facts["field_radius_deg"],
        setting_key=facts["setting_key"],
        trials=trials,
    )


def get_centering_exposure(
    context: ControlContext,
    destination: Any,
    time: TimeInput | None = None,
    filter_name: str | None = None,
) -> CenteringExposure:
    """Choose the centering exposure for a slew destination.

    The work behind ``observatory.mount.slew(center=True)``: it turns the
    destination into a sky position and the time into seconds, then calls
    `choose_centering_exposure`.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the equipment, the science library and the catalog.
    destination : `Target`, `StellarObject` or `SkyPosition`
        Where the telescope will point.
    time : `TimeInput`, optional
        When the frame will be taken. Now when omitted.
    filter_name : `str`, optional
        Use this filter's measurements.

    Returns
    -------
    result : `CenteringExposure`
        See `choose_centering_exposure`.
    """
    from astrometricslib.arguments import to_epoch_seconds
    from wayfindinglib.tasks.control_tasks import hardware_operations

    position = hardware_operations.resolve_destination(context, destination)
    epoch_seconds = None if time is None else to_epoch_seconds(time)
    return choose_centering_exposure(context, position, epoch_seconds=epoch_seconds, filter_name=filter_name)
