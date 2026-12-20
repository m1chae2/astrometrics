"""Place the zero orders of a spectral image from a direct image's catalog.

A spectral image shows each star as a bright dot (the zero order, the light
the grating does not bend) with a long streak (the spectrum) beside it. The
star finder of the astrometry pipeline was built for round stars in direct
images. It judges a dot by its shape, and a zero order is often saturated
and flat-topped, so the shape test is the wrong judge. Professional
slitless pipelines (aXe and Grizli) do not search the spectral image for
stars at all. They place each star where a direct image of the same field
says it is, and then measure there. This module does the same.

The steps are:

1. `find_zero_order_seeds` finds the bright dots of the spectral image with
   no shape test. A few of them are enough to measure how far the direct
   image's sky map is off in the spectral image (the shift, and a small
   rotation when a shift is not enough). The caller does that with the
   existing registration code of `spectral_star_registration`.
2. `place_zero_orders` puts every catalog star of the direct image through
   that sky map. It centers each one on its zero order with the
   trail-subtracted centroid of the spectrum extractor, and keeps the star
   only if the dot is bright enough and the centroid stayed close to where
   the map put it. A catalog star with no zero order there (too faint, or
   off the frame) is dropped, so no spectrum is extracted for it. So is a
   star whose first-order trail is too faint for a usable spectrum
   (`PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE`, a quick check of the light
   along the trail, made before the full extraction).
3. A bright dot that matched no catalog star is kept as an unnamed star, as
   the star finder did, so a strong spectrum of an unlisted star can still
   be saved. Without any sky map, the star at the center of the frame is
   found with the zero-order search of group alignment.

Each result is a `SpectralPlacement` (see `spectral_placement`): the dot's
position, its light and the source of the position (``"placed"``,
``"seed"`` or ``"central"``). Nothing is written onto a star record. The
catalog stars the dots are matched to are `ReferenceStar` values: their sky
positions and their pixel positions in the direct image's stack, read from
the stack's detection table.
"""

import logging
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.wcs.utils import fit_wcs_from_points
from scipy.spatial import cKDTree

from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_bases import factor_for
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pipeline import (
    _capped_extraction_radius_px,
    _is_inside_dispersion_trail,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_placement import (
    CENTRAL_SOURCE,
    PLACED_SOURCE,
    SEED_SOURCE,
    TARGET_SOURCE,
    ReferenceStar,
    SpectralPlacement,
    is_unnamed_placement,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration import (
    _DEFAULT_MAX_MATCH_DISTANCE_PX,
    _MINIMUM_OFFSET_PAIR_COUNT,
    _RESOLVED_PAIR_MINIMUM_SEPARATION_PX,
    _pixel_position,
    _positions_through_wcs,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectroscopy_instrument import (
    SpectroscopyInstrument,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import (
    CENTROID_BOX_HALF_WIDTH_PX,
    CENTROID_WINDOW_HALF_WIDTH_PX,
    SpectrumExtractor,
    _clipped_band_statistics,
    box_pixel_weights,
    sky_bands,
)
from astrometricslib.pipelines.stacking.processing.group_alignment import (
    detect_star_centroids,
    find_zero_order_position,
)
from astrometricslib.utilities.robust_statistics import robust_sigma
from astrometricslib.utilities.spectroscopy_models import SpectroscopyConfig

logger = logging.getLogger(__name__)

# The faintest zero order that is kept, as the net light in a small circle
# over the noise of that circle (the scatter of the sky ring, times the
# square root of the pixels in the circle). 5 is the detection threshold the
# star finder used on spectral images before this module, so placement does
# not admit a zero order that the finder would have missed. It is a design
# estimate, not yet measured on real spectral stacks.
PLACEMENT_MINIMUM_SIGNAL_TO_NOISE = TunedParameter(
    name="spectroscopy.placement_minimum_signal_to_noise",
    default=5.0,
    unit="signal-to-noise",
    description="The faintest zero order, over the noise, that a placed star must have to be kept.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({
        EquipmentKind.TELESCOPE,
        EquipmentKind.CAMERA,
        EquipmentKind.FILTER_OR_GRATING,
    }),
    register_entry="SPE-D60",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Alcor",),
    allowed_range=(3.0, 20.0),
    minimum_sample=5,  # a sample is a spectral stack with a plate-solved direct stack of the same field
)

# The faintest quick trail estimate whose star is passed on for extraction.
# The estimate (`estimate_trail_signal_to_noise`) adds the sky-subtracted light
# of a coarse set of reading boxes along the expected first-order trail and
# divides by the noise of those boxes (the scatter of the sky beside them). A
# star below this limit would give a spectrum too noisy to use (its own
# signal-to-noise ratio is below the feature limit of 7), so the full
# extraction, which costs far more, is skipped. The Alcor re-run of
# 2026-11-29 on a library copy gave 321 spectra, 45 of them usable, with the
# estimate and the spectrum's own signal-to-noise for each. The two are
# related (log-log slope 0.61, scatter 0.52 dex, 242 spectra with both
# positive), but loosely, so the limit is not read from the fit. It is set
# below the weakest usable spectrum that has a trail of its own, 23.3, with a
# margin: 15 keeps 44 of the 45 and skips 181 of the 275 unusable ones. The
# one it loses lies on the trail of Alcor, a much brighter star, so its
# "spectrum" is the neighbor's light.
PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE = TunedParameter(
    name="spectroscopy.placement_minimum_trail_signal_to_noise",
    default=15.0,
    unit="signal-to-noise",
    description="The faintest quick trail estimate, over its noise, whose star is passed on for extraction.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.TUNED_PARAMETER,
    equipment=frozenset({
        EquipmentKind.TELESCOPE,
        EquipmentKind.CAMERA,
        EquipmentKind.FILTER_OR_GRATING,
    }),
    register_entry="SPE-D60",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Alcor",),
    allowed_range=(1.0, 200.0),
    minimum_sample=5,  # a sample is a spectral stack with a plate-solved direct stack of the same field
)

# The distance between the reading boxes of the quick trail estimate, along the
# trail. The full extraction reads every pixel; the estimate only needs the
# total light, so it reads one box in this many. 8 px is a few pixels more
# than a star's width (2.33 px on the reference setup), so the boxes are
# almost independent.
TRAIL_ESTIMATE_STEP_PX = 8

# A grating sends its second order twice as far from the zero order as its
# first order (the grating equation: the angle grows with the order number),
# so the second order runs from twice the first order's start to twice its
# end. This is physics, not a tuned value.
SECOND_ORDER_DISTANCE_FACTOR = 2

# The fewest reading boxes on the image for the estimate to count.
_TRAIL_ESTIMATE_MINIMUM_BOXES = 3

# How far the trail-subtracted centroid may move a star from the place the
# sky map gave it (or from the seed it started at). The sky map is good to
# about a pixel, so 1.3 star widths (3 px on the reference setup, where a
# star is 2.33 px wide) leaves room for that and for the bias the trail
# removal corrects. A larger move means the centroid has left the star: it
# is following a neighbor or noise. It scales with the star width, so a
# coarser or finer camera gets the same fraction of a star. A design
# estimate.
PLACEMENT_MAXIMUM_SHIFT_PX = TunedParameter(
    name="spectroscopy.placement_maximum_shift_px",
    default=factor_for(3.0, RunBasis.STAR_WIDTH_PX),
    unit="× star width",
    description="The farthest the zero-order centroid may move a star from its mapped position.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="SPE-D60",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Alcor",),
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=3.0,
)

# The radius of the circle whose light counts as the zero order. 1.5 star
# widths (3.5 px on the reference setup) holds most of a round star's light
# and, for a faint one, little more sky than star. The sky ring starts where
# the centroid window ends (`CENTROID_WINDOW_HALF_WIDTH_PX`). A design
# estimate.
PLACEMENT_APERTURE_RADIUS_PX = TunedParameter(
    name="spectroscopy.placement_aperture_radius_px",
    default=factor_for(3.5, RunBasis.STAR_WIDTH_PX),
    unit="× star width",
    description="The radius of the circle that measures the light of a placed zero order.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="SPE-D60",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("Alcor",),
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=3.5,
)

# The fewest sky pixels the ring must hold for the sky level and its noise
# to be read. A zero order closer to the frame edge than the ring is wide
# cannot be measured, and its streak would run off the frame as well.
_MINIMUM_RING_PIXELS = 12


@dataclass(frozen=True)
class DispersionGeometry:
    """The spectrograph facts that placement needs.

    Attributes
    ----------
    extractor : `SpectrumExtractor`
        Centers a zero order with the trail removed (see
        `SpectrumExtractor._compute_centroid_reference_point`).
    orientation : `str`
        ``"horizontal"`` or ``"vertical"``, the direction of the streak.
    tilt_degrees : `float`
        The streak's tilt in the convention of the extractor's flare-mask
        mode, which the trail removal reads.
    trail_side : `int`
        ``1`` when the streak leaves its zero order toward larger pixel
        numbers along the dispersion axis, ``-1`` when toward smaller ones.
    dispersion_vector : `numpy.ndarray`
        Unit vector ``(x, y)`` along the streak.
    zero_order_offset_px : `float`
        How far from its zero order a star's streak starts.
    expected_length_px : `float`
        How long the streak is.
    extraction_radius : `float`
        Half the width of the reading box, in pixels. A dot within this
        distance of a streak's line, along its length, is on that streak.
    dispersion_offset_px : `tuple` [`float`, `float`]
        The fine-tuning shift ``(x, y)`` the full extraction adds to every
        star's position before it measures the trail.
    """

    extractor: SpectrumExtractor
    orientation: str
    tilt_degrees: float
    trail_side: int
    dispersion_vector: np.ndarray
    zero_order_offset_px: float
    expected_length_px: float
    extraction_radius: float
    dispersion_offset_px: tuple[float, float] = (0.0, 0.0)

    @classmethod
    def from_configuration(cls, configuration: SpectroscopyConfig) -> DispersionGeometry:
        """Read the geometry from a spectroscopy configuration.

        Parameters
        ----------
        configuration : `SpectroscopyConfig`
            The camera and grating settings.

        Returns
        -------
        geometry : `DispersionGeometry`
            The streak direction, start and length, and an extractor.
        """
        instrument = SpectroscopyInstrument(configuration)
        # The flare-mask mode follows a tilt of the opposite sign to the
        # dispersion vector when the streak is horizontal (see
        # `SpectroscopyPipeline._extract_flare_masked`).
        tilt_degrees = (
            -configuration.dispersion_angle_degrees
            if configuration.dispersion_orientation == "horizontal"
            else configuration.dispersion_angle_degrees
        )
        return cls(
            extractor=SpectrumExtractor(radius=configuration.extraction_radius),
            orientation=configuration.dispersion_orientation,
            tilt_degrees=float(tilt_degrees),
            trail_side=1 if configuration.dispersion_direction == "positive" else -1,
            dispersion_vector=instrument.get_dispersion_vector(),
            zero_order_offset_px=float(instrument.zero_order_offset_px),
            expected_length_px=float(instrument.expected_length_px),
            extraction_radius=float(configuration.extraction_radius),
            dispersion_offset_px=(
                float(configuration.dispersion_offset_x),
                float(configuration.dispersion_offset_y),
            ),
        )


@dataclass(frozen=True)
class _ZeroOrderMeasurement:
    """What was measured at one zero order.

    Attributes
    ----------
    x, y : `float`
        The centered position, in pixels.
    flux : `float`
        The light in the circle over the sky level, in the image's units.
    peak : `float`
        The brightest pixel of the circle over the sky level. A saturated
        zero order shows its flat top here.
    signal_to_noise : `float`
        The flux over the noise of the circle.
    shift_px : `float`
        How far the centering moved the position.
    """

    x: float
    y: float
    flux: float
    peak: float
    signal_to_noise: float
    shift_px: float


def _clean_plane(image: AstrometricsImage) -> np.ndarray:
    """Get an image as one 2-D array with no missing values.

    Parameters
    ----------
    image : `AstrometricsImage`
        The spectral image.

    Returns
    -------
    plane : `numpy.ndarray`
        The pixels as 64-bit floats, a color image collapsed to one plane,
        with missing values replaced by zero.
    """
    data = image.data
    if data.ndim == 3:
        from astrometricslib._internal.drivers.fits_access import collapse_to_2d

        data = collapse_to_2d(data)
    return np.nan_to_num(np.asarray(data, dtype=np.float64))


def _measure_aperture(plane: np.ndarray, x: float, y: float) -> tuple[float, float, float] | None:
    """Measure the light of the dot at a position.

    The sky level is the median of a ring around the dot, which starts where
    the centroid window ends, and the noise is the robust scatter of that
    ring.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The 2-D image.
    x, y : `float`
        The center of the circle, in pixels.

    Returns
    -------
    measurement : `tuple` [`float`, `float`, `float`] or `None`
        The flux, the peak and the signal-to-noise, or `None` when the ring
        has too few pixels (the dot is at the frame edge).
    """
    height, width = plane.shape
    box_half_width = round(float(resolve(CENTROID_BOX_HALF_WIDTH_PX).value))
    ring_inner_radius = float(resolve(CENTROID_WINDOW_HALF_WIDTH_PX).value)
    aperture_radius = float(resolve(PLACEMENT_APERTURE_RADIUS_PX).value)
    center_x, center_y = round(x), round(y)
    x_low, x_high = max(0, center_x - box_half_width), min(width, center_x + box_half_width + 1)
    y_low, y_high = max(0, center_y - box_half_width), min(height, center_y + box_half_width + 1)
    box = plane[y_low:y_high, x_low:x_high]
    rows, columns = np.mgrid[y_low:y_high, x_low:x_high]
    distance_squared = (columns - x) ** 2 + (rows - y) ** 2
    ring = box[distance_squared >= ring_inner_radius**2]
    in_aperture = distance_squared <= aperture_radius**2
    if len(ring) < _MINIMUM_RING_PIXELS or not in_aperture.any():
        return None
    sky_level = float(np.median(ring))
    noise_per_pixel = float(robust_sigma(ring))
    net = box[in_aperture] - sky_level
    flux = float(net.sum())
    noise = noise_per_pixel * float(np.sqrt(in_aperture.sum()))
    if noise > 0:
        signal_to_noise = flux / noise
    else:
        signal_to_noise = float("inf") if flux > 0 else 0.0
    return flux, float(net.max()), signal_to_noise


def _measure_zero_order(
    plane: np.ndarray, start: tuple[float, float], geometry: DispersionGeometry
) -> _ZeroOrderMeasurement | None:
    """Center a zero order and decide whether it is really there.

    The position is centered with the trail removed,
    then measured. The result is `None` when the dot is fainter
    than `PLACEMENT_MINIMUM_SIGNAL_TO_NOISE` or the centering moved farther
    than `PLACEMENT_MAXIMUM_SHIFT_PX`.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The 2-D image.
    start : `tuple` [`float`, `float`]
        Where the dot should be, ``(x, y)``.
    geometry : `DispersionGeometry`
        The streak direction, which the trail removal needs.

    Returns
    -------
    measurement : `_ZeroOrderMeasurement` or `None`
        The centered position and its light, or `None` when the dot is not
        kept.
    """
    height, width = plane.shape
    if not (0 <= start[0] < width and 0 <= start[1] < height):
        return None
    x, y = geometry.extractor._compute_centroid_reference_point(
        plane, start, geometry.orientation, geometry.tilt_degrees, geometry.trail_side
    )
    shift = float(np.hypot(x - start[0], y - start[1]))
    if shift > resolve(PLACEMENT_MAXIMUM_SHIFT_PX).value:
        return None
    measured = _measure_aperture(plane, x, y)
    if measured is None:
        return None
    flux, peak, signal_to_noise = measured
    if flux <= 0 or signal_to_noise < resolve(PLACEMENT_MINIMUM_SIGNAL_TO_NOISE).value:
        return None
    return _ZeroOrderMeasurement(float(x), float(y), flux, peak, float(signal_to_noise), shift)


def _placement_from_measurement(
    index: int, measurement: _ZeroOrderMeasurement, position_source: str, star_id: str | None = None
) -> SpectralPlacement:
    """Build a placement from a measured zero order.

    Parameters
    ----------
    index : `int`
        The number in the placeholder id ``Star_<index>``, used when no
        `star_id` is given.
    measurement : `_ZeroOrderMeasurement`
        What was measured.
    position_source : `str`
        ``"placed"``, ``"seed"`` or ``"central"``.
    star_id : `str`, optional
        The id of the catalog star the dot belongs to.

    Returns
    -------
    placement : `SpectralPlacement`
        The dot, with a placeholder id when no `star_id` is given.
    """
    return SpectralPlacement(
        star_id=f"Star_{index}" if star_id is None else star_id,
        x=measurement.x,
        y=measurement.y,
        position_source=position_source,
        radius_px=float(resolve(PLACEMENT_APERTURE_RADIUS_PX).value),
        flux=measurement.flux,
        peak=measurement.peak,
        signal_to_noise=measurement.signal_to_noise,
    )


def find_zero_order_seeds(
    image: AstrometricsImage, configuration: SpectroscopyConfig
) -> list[SpectralPlacement]:
    """Find the bright dots of a spectral image, with no shape test.

    Each dot is a brightness peak of the image (the centroid search of group
    alignment, with saturated peaks allowed). It is then centered and
    measured as a placed star is, so it must also pass the signal-to-noise
    and shift limits. A few of these, matched to a direct image's stars,
    fix the offset between the two sky maps.

    Parameters
    ----------
    image : `AstrometricsImage`
        The spectral image.
    configuration : `SpectroscopyConfig`
        The camera and grating settings.

    Returns
    -------
    seeds : `list` [`SpectralPlacement`]
        The unnamed dots, brightest first, with ``position_source``
        ``"seed"``.
    """
    return find_zero_order_seeds_in_plane(_clean_plane(image), configuration)


def find_zero_order_seeds_in_plane(
    plane: np.ndarray, configuration: SpectroscopyConfig
) -> list[SpectralPlacement]:
    """Find the bright dots of a 2-D spectral image, with no shape test.

    See `find_zero_order_seeds`.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The 2-D image, with no missing values.
    configuration : `SpectroscopyConfig`
        The camera and grating settings.

    Returns
    -------
    seeds : `list` [`SpectralPlacement`]
        The unnamed dots, brightest first, with ``position_source``
        ``"seed"``.
    """
    geometry = DispersionGeometry.from_configuration(configuration)
    measurements = []
    for row, column in detect_star_centroids(plane, skip_saturated=False):
        measurement = _measure_zero_order(plane, (float(column), float(row)), geometry)
        if measurement is not None:
            measurements.append(measurement)
    measurements.sort(key=lambda found: found.flux, reverse=True)
    seeds = [
        _placement_from_measurement(index, found, SEED_SOURCE) for index, found in enumerate(measurements, 1)
    ]
    # A bright streak has many bright points along it. They are not stars,
    # and they would add false votes to the offset search.
    return _drop_seeds_on_streaks(seeds, geometry, drop_on_mirror=False)


def solution_rotated_onto_spectral_image(
    seeds: list[SpectralPlacement], reference_stars: list[ReferenceStar], reference_wcs: Any
) -> Any | None:
    """Move a solved stack's sky map onto a spectral image that is turned.

    `solution_shifted_onto_spectral_image` handles a pure shift. The grating
    can also turn a little from the direct image's angle, so when no shift
    fits, the seeds are matched to the mapped catalog stars with a
    similarity transform (shift, rotation and scale), as the naming step does.
    The map is then fitted again on the spectral image's own pixels.

    Parameters
    ----------
    seeds : `list` [`SpectralPlacement`]
        The bright dots of the spectral image.
    reference_stars : `list` [`ReferenceStar`]
        The stars of the direct image.
    reference_wcs : `astropy.wcs.WCS`
        The direct image's sky map.

    Returns
    -------
    spectral_wcs : `astropy.wcs.WCS` or `None`
        A sky map for the spectral image, or `None` when fewer than
        `_MINIMUM_OFFSET_PAIR_COUNT` seeds land on mapped stars.
    """
    import astroalign

    reference_by_id = {star.star_id: star for star in reference_stars if star.star_id}
    placed = _positions_through_wcs(list(reference_by_id.values()), reference_wcs)
    seed_points = np.array([position for seed in seeds if (position := _pixel_position(seed)) is not None])
    minimum_pairs = int(resolve(_MINIMUM_OFFSET_PAIR_COUNT).value)
    if len(placed) < minimum_pairs or len(seed_points) < minimum_pairs:
        return None
    placed_ids = list(placed)
    placed_points = np.array([placed[star_id] for star_id in placed_ids])
    try:
        transform, _ = astroalign.find_transform(seed_points, placed_points)
    except astroalign.MaxIterError, ValueError:
        return None
    distances, _ = cKDTree(placed_points).query(transform(seed_points))
    if int((distances <= resolve(_DEFAULT_MAX_MATCH_DISTANCE_PX).value).sum()) < minimum_pairs:
        return None
    spectral_points = transform.inverse(placed_points)
    sky = SkyCoord(
        [float(reference_by_id[star_id].right_ascension) for star_id in placed_ids] * u.deg,
        [float(reference_by_id[star_id].declination) for star_id in placed_ids] * u.deg,
    )
    try:
        spectral_wcs = fit_wcs_from_points(
            (spectral_points[:, 0], spectral_points[:, 1]), sky, projection="TAN", sip_degree=None
        )
    except (ValueError, np.linalg.LinAlgError) as error:
        logger.info("No rotated sky map: the fit failed: %s", error)
        return None
    logger.info(
        "Spectral image sky map from a similarity transform: rotation %.2f deg, scale %.4f.",
        np.degrees(transform.rotation),
        transform.scale,
    )
    return spectral_wcs


def _place_catalog_stars(
    plane: np.ndarray,
    reference_stars: list[ReferenceStar],
    sky_map: Any,
    geometry: DispersionGeometry,
) -> list[SpectralPlacement]:
    """Put each catalog star through the sky map and keep real zero orders.

    Brighter catalog stars (by magnitude) are placed first, so when two
    catalog entries sit within one star's reach (a primary and a companion
    listed 4 px apart), the brighter keeps the zero order.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The 2-D spectral image.
    reference_stars : `list` [`ReferenceStar`]
        The stars of the direct image.
    sky_map : `astropy.wcs.WCS`
        A sky map for the spectral image.
    geometry : `DispersionGeometry`
        The streak direction.

    Returns
    -------
    placed : `list` [`SpectralPlacement`]
        The dots whose zero order was found, named by their reference star
        and with ``position_source`` ``"placed"``.
    """
    minimum_separation = float(resolve(_RESOLVED_PAIR_MINIMUM_SEPARATION_PX).value)
    by_id = {star.star_id: star for star in reference_stars if star.star_id}
    positions = _positions_through_wcs(list(by_id.values()), sky_map)
    ordered_ids = sorted(
        positions,
        key=lambda star_id: 99.0 if by_id[star_id].magnitude is None else float(by_id[star_id].magnitude),
    )
    placed: list[SpectralPlacement] = []
    kept_points: list[tuple[float, float]] = []
    dropped = 0
    for star_id in ordered_ids:
        measurement = _measure_zero_order(plane, positions[star_id], geometry)
        if measurement is None or any(
            np.hypot(measurement.x - px, measurement.y - py) < minimum_separation for px, py in kept_points
        ):
            dropped += 1
            continue
        placed.append(_placement_from_measurement(0, measurement, PLACED_SOURCE, star_id=star_id))
        kept_points.append((measurement.x, measurement.y))
    logger.info(
        "Placed %s of %s catalog stars by their sky positions; %s had no zero order there.",
        len(placed),
        len(ordered_ids),
        dropped,
    )
    return placed


def place_zero_orders(
    image: AstrometricsImage,
    configuration: SpectroscopyConfig,
    seeds: list[SpectralPlacement],
    reference_stars: list[ReferenceStar] | None = None,
    sky_map: Any | None = None,
    target_star_ids: Collection[str] = (),
) -> list[SpectralPlacement]:
    """List the stars whose spectra can be extracted from a spectral image.

    With a sky map, every catalog star is placed through it (see
    `_place_catalog_stars`). A seed that duplicates a placed star is
    dropped; a seed that matched no catalog star stays as an unnamed star,
    so a strong spectrum with no catalog name can still be saved. An unnamed
    seed that sits on a brighter star's streak is dropped, because a bright
    point on a streak is not a star.

    Without a sky map, only the seeds remain, and the star at the center of
    the frame is added when no seed is there (the central target of a
    standard-star stack).

    A placed or seed star whose quick trail estimate is below
    `PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE` is left out of the result,
    because its spectrum would be too noisy to use. The central target and
    the stack's own target star (`target_star_ids`) are always kept: they are
    the stars the observation was made for, however the estimate reads.

    Parameters
    ----------
    image : `AstrometricsImage`
        The spectral image.
    configuration : `SpectroscopyConfig`
        The camera and grating settings.
    seeds : `list` [`SpectralPlacement`]
        The bright dots from `find_zero_order_seeds`, possibly named by the
        registration step.
    reference_stars : `list` [`ReferenceStar`], optional
        The stars of the direct image.
    sky_map : `astropy.wcs.WCS`, optional
        A sky map for this spectral image, or `None` when there is none.
    target_star_ids : `collections.abc.Collection` [`str`], optional
        The ids of the stack's own target star, which the trail check never
        removes.

    Returns
    -------
    stars : `list` [`SpectralPlacement`]
        The dots, brightest first, each with ``position_source``
        ``"placed"``, ``"seed"`` or ``"central"``.
    """
    plane = _clean_plane(image)
    geometry = DispersionGeometry.from_configuration(configuration)
    minimum_separation = float(resolve(_RESOLVED_PAIR_MINIMUM_SEPARATION_PX).value)
    placed = (
        _place_catalog_stars(plane, list(reference_stars or []), sky_map, geometry)
        if sky_map is not None
        else []
    )
    placed_ids = {star.star_id for star in placed}
    stars = list(placed)
    for seed in seeds:
        position = _pixel_position(seed)
        if position is None or seed.star_id in placed_ids:
            continue
        if any(
            np.hypot(position[0] - kept[0], position[1] - kept[1]) < minimum_separation
            for star in stars
            if (kept := _pixel_position(star)) is not None
        ):
            continue
        stars.append(seed)
    if sky_map is None:
        stars = _add_central_target(plane, stars, geometry, minimum_separation)
    stars = _keep_stars_with_a_usable_trail(plane, stars, geometry, target_star_ids)
    stars.sort(key=lambda star: star.flux or 0.0, reverse=True)
    return _drop_seeds_on_streaks(stars, geometry, drop_on_mirror=True)


def estimate_trail_signal_to_noise(
    plane: np.ndarray,
    position: tuple[float, float],
    geometry: DispersionGeometry,
    neighbor_positions: Collection[tuple[float, float]] = (),
) -> float | None:
    """Estimate how strong a star's spectrum will be, without extracting it.

    Reading boxes are placed along the expected first-order trail, one every
    `TRAIL_ESTIMATE_STEP_PX` pixels, where the full extraction reads
    (`SpectroscopyPipeline._extract_via_dispersion_line`), with the same box
    width. Each box is read with the extractor's box and sky-strip code: the
    light is the box total (`box_pixel_weights`) minus the sky level of the
    two bands beside it, and the noise is the scatter of the cleaner of the
    two bands (as `measure_sky` does, so a neighbor's trail in one band does
    not raise it) times the root of the box's squared weights. The sky level
    is the lower of the two band medians, not `measure_sky`'s level. When a
    bright neighbor's trail falls in one band, its scatter raises the
    reference noise of `measure_sky`, the contamination test misses, and the
    sky comes out as the mean of both bands. That mean is too high, and a
    real star (Albireo B) read a negative estimate and was dropped. The
    minimum of two medians is slightly low-biased on clean sky, so the screen
    is a bit more permissive, and the signal-to-noise cut after extraction
    catches the weak stars it lets through. The scatter comes from the image
    itself, so the estimate does not depend on the camera noise model. The
    estimate is the sum of the boxes' light over the square root of the sum
    of their noise squared. It is the signal-to-noise ratio of the whole
    trail, not of one resolution element, so it is a screen, not the final
    number.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The 2-D spectral image.
    position : `tuple` [`float`, `float`]
        The zero order, ``(x, y)``.
    geometry : `DispersionGeometry`
        The streak direction, start and length.
    neighbor_positions : `collections.abc.Collection`, optional
        Each a `tuple` of ``(x, y)``.
        The zero orders of the other stars. A close neighbor shrinks the
        reading box exactly as full extraction does
        (`_capped_extraction_radius_px`), so a bright neighbor's trail does
        not fall into this star's sky bands.

    Returns
    -------
    signal_to_noise : `float` or `None`
        The estimate, or `None` when fewer than `_TRAIL_ESTIMATE_MINIMUM_BOXES`
        boxes could be read on the image.
    """
    height, width = plane.shape
    vector = geometry.dispersion_vector
    start_x = position[0] + geometry.dispersion_offset_px[0] + geometry.zero_order_offset_px * vector[0]
    start_y = position[1] + geometry.dispersion_offset_px[1] + geometry.zero_order_offset_px * vector[1]
    is_horizontal = abs(vector[0]) > abs(vector[1])
    radius = _capped_extraction_radius_px(
        position,
        list(neighbor_positions),
        vector,
        geometry.expected_length_px,
        round(geometry.extraction_radius),
    )
    total_light = 0.0
    total_variance = 0.0
    box_count = 0
    for step in range(0, int(geometry.expected_length_px), TRAIL_ESTIMATE_STEP_PX):
        x, y = int(start_x + step * vector[0]), int(start_y + step * vector[1])
        if not (0 <= x < width and 0 <= y < height):
            continue
        line, center = (plane[:, x], y) if is_horizontal else (plane[y, :], x)
        box_indices, box_weights = box_pixel_weights(line.size, center, radius)
        lower_statistics, upper_statistics = (
            _clipped_band_statistics(band) for band in sky_bands(line, center, radius)
        )
        bands = [statistics for statistics in (lower_statistics, upper_statistics) if statistics is not None]
        if box_indices.size == 0 or not bands:
            continue
        # The sky level is the lower of the two band medians (see the
        # docstring), taken from the band statistics already in hand.
        sky_level = float(min(band[0] for band in bands))
        pixel_noise = float(min(band[1] for band in bands))
        total_light += float(np.sum(box_weights * line[box_indices])) - sky_level * float(np.sum(box_weights))
        total_variance += pixel_noise**2 * float(np.sum(box_weights**2))
        box_count += 1
    if box_count < _TRAIL_ESTIMATE_MINIMUM_BOXES or total_variance <= 0:
        return None
    return float(total_light / np.sqrt(total_variance))


def _keep_stars_with_a_usable_trail(
    plane: np.ndarray,
    stars: list[SpectralPlacement],
    geometry: DispersionGeometry,
    target_star_ids: Collection[str] = (),
) -> list[SpectralPlacement]:
    """Keep the stars whose trail is strong enough for a usable spectrum.

    Each star's trail is estimated (`estimate_trail_signal_to_noise`), the
    estimate is kept in the placement's ``trail_signal_to_noise``,
    and a star below `PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE` is not passed
    on for extraction. The central target and the stack's own target star are
    always kept: they are the stars the observation was made for.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The 2-D spectral image.
    stars : `list` [`SpectralPlacement`]
        The placed, seed and central dots.
    geometry : `DispersionGeometry`
        The streak direction, start and length.
    target_star_ids : `collections.abc.Collection` [`str`], optional
        The ids of the stack's own target star.

    Returns
    -------
    kept : `list` [`SpectralPlacement`]
        The dots at or above the limit, every central dot and the target
        star.
    """
    limit = float(resolve(PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE).value)
    positions = [_pixel_position(star) for star in stars]
    kept: list[SpectralPlacement] = []
    dropped: list[tuple[SpectralPlacement, float | None]] = []
    for index, star in enumerate(stars):
        position = positions[index]
        neighbors = [
            (float(other[0]), float(other[1]))
            for other_index, other in enumerate(positions)
            if other_index != index and other is not None
        ]
        estimate = (
            None if position is None else estimate_trail_signal_to_noise(plane, position, geometry, neighbors)
        )
        if estimate is not None:
            star.trail_signal_to_noise = estimate
        if (
            star.position_source in (CENTRAL_SOURCE, TARGET_SOURCE)
            or star.star_id in target_star_ids
            or (estimate is not None and estimate >= limit)
        ):
            kept.append(star)
        else:
            dropped.append((star, estimate))
    if dropped:
        # Weakest first; a star with no estimate comes before them all.
        dropped.sort(key=lambda item: -1.0 if item[1] is None else item[1])
        logger.info(
            "Kept %s of %s stars: %s have a trail estimate below a signal-to-noise of %.1f: %s.",
            len(kept),
            len(stars),
            len(dropped),
            limit,
            ", ".join(
                f"{star.label} ({'none' if value is None else f'{value:.1f}'})" for star, value in dropped
            ),
        )
    return kept


def _add_central_target(
    plane: np.ndarray, stars: list[SpectralPlacement], geometry: DispersionGeometry, minimum_separation: float
) -> list[SpectralPlacement]:
    """Add the star at the center of the frame when no star is there yet.

    This is the placement of a stack with no sky map and no direct image
    (the standard-star stacks of Sirius and Arcturus): the target is at the
    center, and `find_zero_order_position` finds it there.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The 2-D spectral image.
    stars : `list` [`SpectralPlacement`]
        The dots found so far.
    geometry : `DispersionGeometry`
        The streak direction.
    minimum_separation : `float`
        A star closer than this to the central dot is the same star.

    Returns
    -------
    stars : `list` [`SpectralPlacement`]
        `stars`, with the central target added when it was missing.
    """
    found = find_zero_order_position(plane)
    if found is None:
        return stars
    row, column = found
    if any(
        np.hypot(column - kept[0], row - kept[1]) < minimum_separation
        for star in stars
        if (kept := _pixel_position(star)) is not None
    ):
        return stars
    measurement = _measure_zero_order(plane, (float(column), float(row)), geometry)
    if measurement is None:
        return stars
    next_index = 1 + max(
        (int(star.star_id.split("_")[-1]) for star in stars if is_unnamed_placement(star)), default=0
    )
    return [*stars, _placement_from_measurement(next_index, measurement, CENTRAL_SOURCE)]


def _is_on_trail_of_any(
    owner_positions: list[tuple[float, float]],
    position: tuple[float, float],
    width_px: float,
    direction: np.ndarray,
    start_px: float,
    length_px: float,
) -> bool:
    """Tell whether a position lies on the trail of any of the owner stars.

    Parameters
    ----------
    owner_positions : `list` [`tuple` [`float`, `float`]]
        Pixel positions of the stars whose trails are tested.
    position : `tuple` [`float`, `float`]
        The pixel position to test.
    width_px : `float`
        How far to the side of the trail line still counts, in pixels.
    direction : `numpy.ndarray`
        Unit vector along the trail.
    start_px, length_px : `float`
        Where the trail starts and how long it is, from its owner.

    Returns
    -------
    is_on_trail : `bool`
        Whether the position is inside any owner's trail.
    """
    return any(
        _is_inside_dispersion_trail(position, owner, direction, start_px, length_px, width_px)
        for owner in owner_positions
    )


def _drop_seeds_on_streaks(
    stars: list[SpectralPlacement], geometry: DispersionGeometry, *, drop_on_mirror: bool = True
) -> list[SpectralPlacement]:
    """Drop unnamed seeds that sit on a brighter star's streak.

    The spectroscopy pipeline drops a detection that is not sharp and lies on
    a brighter star's streak. A seed has no sharpness, so the rule is
    applied here: a bright point on a streak is dropped if it has no catalog
    name. A named star (placed or matched) is kept, since a real companion
    can sit on a streak.

    A bright star also has a weak negative first order on the other side
    of its zero order, a mirror image of the streak (3 to 5% of the positive
    order, measured on Mizar, Vega, Alhena, Deneb and gamma Cas). The mirror
    streak starts and ends as far from the zero order as the positive one.
    The grating also sends a second order on each side, twice as far from the
    zero order as the first: it runs from twice the first order's start to
    twice its end. A noise blob on any of these would be kept as a star, so
    an unnamed seed there is dropped too. These tests run only after the
    seeds are matched to the catalog (`place_zero_orders`): before that a
    real catalog star there would still look unnamed and be dropped.

    Parameters
    ----------
    stars : `list` [`SpectralPlacement`]
        The dots, brightest first.
    geometry : `DispersionGeometry`
        The streak's direction, start and length.
    drop_on_mirror : `bool`, optional
        Also drop unnamed seeds on the negative first order and on the
        second orders. Leave it `False` while the seeds are not yet matched
        to the catalog.

    Returns
    -------
    kept : `list` [`SpectralPlacement`]
        `stars` without the unnamed seeds on a streak, its mirror or
        a second order.
    """
    kept: list[SpectralPlacement] = []
    dropped_positions: list[tuple[float, float]] = []
    dropped_on_negative_order = 0
    dropped_on_second_order = 0
    for star in stars:
        position = _pixel_position(star)
        if position is not None and is_unnamed_placement(star):
            owner_positions = [
                owner_position for owner in kept if (owner_position := _pixel_position(owner)) is not None
            ]

            is_on_streak = _is_on_trail_of_any(
                owner_positions,
                position,
                geometry.extraction_radius,
                geometry.dispersion_vector,
                geometry.zero_order_offset_px,
                geometry.expected_length_px,
            )
            is_on_negative_order = (
                drop_on_mirror
                and not is_on_streak
                and _is_on_trail_of_any(
                    owner_positions,
                    position,
                    geometry.extraction_radius,
                    -geometry.dispersion_vector,
                    geometry.zero_order_offset_px,
                    geometry.expected_length_px,
                )
            )
            is_on_second_order = (
                drop_on_mirror
                and not is_on_streak
                and not is_on_negative_order
                and any(
                    _is_on_trail_of_any(
                        owner_positions,
                        position,
                        geometry.extraction_radius,
                        direction,
                        SECOND_ORDER_DISTANCE_FACTOR * geometry.zero_order_offset_px,
                        SECOND_ORDER_DISTANCE_FACTOR * geometry.expected_length_px,
                    )
                    for direction in (geometry.dispersion_vector, -geometry.dispersion_vector)
                )
            )
            if is_on_streak or is_on_negative_order or is_on_second_order:
                dropped_positions.append(position)
                dropped_on_negative_order += int(is_on_negative_order)
                dropped_on_second_order += int(is_on_second_order)
                continue
        kept.append(star)
    # One line for all of them: a crowded field drops dozens of dots.
    if dropped_positions:
        logger.info(
            "Dropped %d unnamed dot(s) on a brighter star's streak (%d of them on its negative first "
            "order, %d on a second order), at: %s.",
            len(dropped_positions),
            dropped_on_negative_order,
            dropped_on_second_order,
            ", ".join(f"({x:.1f}, {y:.1f})" for x, y in dropped_positions),
        )
    return kept


def build_zero_order_placements(
    image: AstrometricsImage, configuration: SpectroscopyConfig
) -> list[SpectralPlacement]:
    """Find the stars of a spectral image that has no direct image.

    This is what the single-frame callers and the scripts use: the stars are
    the bright dots of the image (the seeds), and the star at the center of
    the frame is added when it is missing.

    Parameters
    ----------
    image : `AstrometricsImage`
        The spectral image.
    configuration : `SpectroscopyConfig`
        The camera and grating settings.

    Returns
    -------
    placements : `list` [`SpectralPlacement`]
        The dots, brightest first.
    """
    seeds = find_zero_order_seeds(image, configuration)
    return place_zero_orders(image, configuration, seeds)
