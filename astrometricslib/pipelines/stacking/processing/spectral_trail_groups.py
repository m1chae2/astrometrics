"""Purpose: Choose the exposure groups each star of a spectral stack uses.

Description: A spectral stack blends exposure groups pixel by pixel. That
works for the sky and for faint trails, but a bright star's first-order trail
(its spectrum) is bright in the long groups and runs into the top of the
camera's linear range there. The blend masks only pixels at the group's own
plateau, so pixels just below it keep their full weight, and they read low.
Dark absorption lines then look shallower. Along one trail the blend also
switches between groups from pixel to pixel, which leaves a seam in the
spectrum.

This module fixes both for the trails. Each bright dot of the stack (a zero
order) has a trail whose position is known from the instrument geometry. For
every trail it measures the peak in each group stack and keeps the groups
whose peak stays below the spectral trust limit (`SPECTRAL_TRUST_LIMIT`).
That one set of groups is used along the whole trail. Where two trails
overlap, the brighter star's set is used. Outside the trails, the ordinary
per-pixel blend stays as it is.

The result is a set of masks, one per group, that mark where the group must be
left out. `combine_exposure_group_images` applies them when it averages.
"""

import logging
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from photutils.aperture import RectangularAperture

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)

logger = logging.getLogger(__name__)

# The most a spectral group stack may read at a star's trail peak, as a share
# of full scale, for that group to be trusted for the star's spectrum. It is
# also the top of the pixel range in which the brightness ratio between two
# groups is measured. Above it a sensor's response bends over (the
# ASI533MM Pro leaves its linear range near 0.9 of full scale, and a stack of
# calibrated frames reaches its own plateau at 0.74 to 0.84), and the blend's
# own saturation mask starts only at 0.9 of that plateau, so pixels between
# this limit and the mask read low and shallow a line. Half to 0.7 of full
# scale was the range the design asked for; the value is set by the Vega
# groups (see the measured_on field): the brightest group whose trail peak
# stays below it still gives the deep Balmer lines of an A0 star.
SPECTRAL_TRUST_LIMIT = TunedParameter(
    name="stacking.spectral_trust_limit",
    default=0.6,
    unit="fraction of full scale",
    description=(
        "Highest trail peak, as a share of full scale, at which an exposure group is used for a "
        "star's spectrum in a spectral stack."
    ),
    role=ParameterRole.JUDGMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="STK-D69",
    status=EvidenceStatus.DESIGN_ESTIMATE,
)


@dataclass(frozen=True)
class TrailGeometry:
    """Where a star's first-order trail lies, relative to its zero order.

    Attributes
    ----------
    dispersion_vector : `numpy.ndarray`
        Unit vector ``(x, y)`` along the trail.
    offset_px : `float`
        How far from the zero order the trail starts.
    length_px : `float`
        How long the trail is.
    box_half_width_px : `float`
        Half the width of the box the spectrum is read from. The trail peak is
        measured in this box.
    region_half_width_px : `float`
        Half the width of the whole region that takes the star's choice: the
        reading box and the sky bands beside it.
    """

    dispersion_vector: np.ndarray
    offset_px: float
    length_px: float
    box_half_width_px: float
    region_half_width_px: float


@dataclass(frozen=True)
class TrailStarChoice:
    """The groups chosen for one star's trail.

    Attributes
    ----------
    position : `tuple` [`float`, `float`]
        The star's zero order, ``(x, y)``.
    peaks : `tuple` [`float`]
        The highest pixel of the trail box in each group stack, as a share of
        full scale. One entry per group.
    used : `tuple` [`bool`]
        Whether each group is used for the trail.
    all_above_limit : `bool`
        `True` when no group stayed below the limit, so the group with the
        lowest peak alone was used.
    """

    position: tuple[float, float]
    peaks: tuple[float, ...]
    used: tuple[bool, ...]
    all_above_limit: bool


@dataclass(frozen=True, eq=False)
class TrailGroupChoices:
    """The result of choosing groups for every trail of a stack.

    Attributes
    ----------
    exclusion_masks : `list` [`numpy.ndarray`]
        For each group, `True` where the group must be left out because a
        trail's chosen set does not hold it. All `False` outside the trails.
    stars : `tuple` [`TrailStarChoice`]
        One entry per star, brightest first.
    """

    exclusion_masks: list[np.ndarray]
    stars: tuple[TrailStarChoice, ...]


def trail_region(
    shape: tuple[int, int],
    star_position: tuple[float, float],
    geometry: TrailGeometry,
    half_width_px: float,
) -> tuple[tuple[slice, slice], np.ndarray]:
    """Mark the pixels of one star's trail.

    The trail is a rectangle that starts `geometry.offset_px` from the zero
    order and runs `geometry.length_px` along the dispersion direction,
    `half_width_px` to each side of its line. The rectangle is a photutils
    `RectangularAperture` turned to the dispersion direction, cut to the
    image.

    Parameters
    ----------
    shape : `tuple` [`int`, `int`]
        The image shape, ``(rows, columns)``.
    star_position : `tuple` [`float`, `float`]
        The star's zero order, ``(x, y)``.
    geometry : `TrailGeometry`
        The direction, start and length of the trail.
    half_width_px : `float`
        Half the width of the rectangle.

    Returns
    -------
    window : `tuple` [`slice`, `slice`]
        The rows and the columns of a box that holds the rectangle.
    inside : `numpy.ndarray`
        A boolean array the size of the window, `True` inside the rectangle.
        The window is empty (and so is this array) when the trail lies
        outside the image.
    """
    vector = np.asarray(geometry.dispersion_vector, dtype=np.float64)
    center = (
        np.asarray(star_position, dtype=np.float64) + (geometry.offset_px + geometry.length_px / 2.0) * vector
    )
    aperture = RectangularAperture(
        (float(center[0]), float(center[1])),
        w=geometry.length_px,
        h=2.0 * half_width_px,
        theta=float(np.arctan2(vector[1], vector[0])),
    )
    mask = aperture.to_mask(method="center")
    slices, mask_slices = mask.get_overlap_slices(shape)
    if slices is None:
        return (slice(0, 0), slice(0, 0)), np.zeros((0, 0), dtype=bool)
    return slices, mask.data[mask_slices] > 0


def choose_trail_groups(
    images: list[np.ndarray],
    star_positions: list[tuple[float, float]],
    geometry: TrailGeometry,
    trust_limit: float | None = None,
) -> TrailGroupChoices:
    """Choose one set of exposure groups for each star's trail.

    For every star, the peak of its trail box is read in each group stack. A
    group is used for the star when that peak is below `trust_limit`. If no
    group is, the group with the lowest peak is used alone, since a spectrum
    from a group near saturation is better than none. The same set serves the
    whole trail, so the blend has no seam along it. The stars are given
    brightest first; where two trails overlap, the brighter star's set is
    used.

    Parameters
    ----------
    images : `list` [`numpy.ndarray`]
        The stacked image of each group, all the same 2-D shape, as shares of
        full scale.
    star_positions : `list` [`tuple` [`float`, `float`]]
        The zero orders, ``(x, y)``, brightest first.
    geometry : `TrailGeometry`
        Where a trail lies relative to its zero order.
    trust_limit : `float`, optional
        The highest trail peak a group may have and still be used. Defaults to
        `SPECTRAL_TRUST_LIMIT`.

    Returns
    -------
    choices : `TrailGroupChoices`
        The mask of pixels each group must be left out of, and the choice made
        for each star.
    """
    if trust_limit is None:
        trust_limit = resolve(SPECTRAL_TRUST_LIMIT).value
    shape = images[0].shape[-2:]
    group_count = len(images)
    labels = np.full(shape, -1, dtype=np.int32)
    chosen: list[TrailStarChoice] = []
    used_table = np.ones((len(star_positions) + 1, group_count), dtype=bool)
    for star_index, position in enumerate(star_positions):
        window, inside_box = trail_region(shape, position, geometry, geometry.box_half_width_px)
        peaks = []
        for image in images:
            values = np.asarray(image)[..., window[0], window[1]]
            values = np.where(inside_box, values, -np.inf)
            peak = float(np.max(values)) if values.size and inside_box.any() else 0.0
            peaks.append(peak if np.isfinite(peak) else 0.0)
        used = [peak < trust_limit for peak in peaks]
        all_above_limit = not any(used)
        if all_above_limit:
            used[int(np.argmin(peaks))] = True
        used_table[star_index] = used
        chosen.append(
            TrailStarChoice(
                position=(float(position[0]), float(position[1])),
                peaks=tuple(peaks),
                used=tuple(used),
                all_above_limit=all_above_limit,
            )
        )
    # Paint the faintest star first, so a brighter star's trail overwrites it
    # where the two overlap.
    for star_index in reversed(range(len(star_positions))):
        window, inside = trail_region(
            shape, star_positions[star_index], geometry, geometry.region_half_width_px
        )
        if inside.any():
            region = labels[window]
            region[inside] = star_index
    label_rows = np.where(labels >= 0, labels, len(star_positions))
    exclusion_masks = [~used_table[label_rows, group] for group in range(group_count)]
    return TrailGroupChoices(exclusion_masks=exclusion_masks, stars=tuple(chosen))


def trail_geometry_for_camera(
    camera_name: str,
    tilt_degrees: float | None = None,
) -> tuple[TrailGeometry, Callable[[np.ndarray], list[tuple[float, float]]]]:
    """Read a camera's trail geometry and make a finder of zero orders.

    Parameters
    ----------
    camera_name : `str`
        The camera that took the frames, whose spectroscopy settings give the
        dispersion direction, start and length.
    tilt_degrees : `float`, optional
        The measured tilt of the trail, in the convention of the
        spectroscopy setting ``dispersion_angle_degrees``. Left out, the
        configured tilt is used.

    Returns
    -------
    geometry : `TrailGeometry`
        The trail geometry.
    find_zero_orders : `Callable`
        A function that takes a 2-D image and returns the zero orders found in
        it, ``(x, y)``, brightest first.
    """
    from astrometricslib.pipelines.spectroscopy.pre_processing.held_parameter_values import held_value
    from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import (
        SKY_BAND_GAP_PX,
        SKY_BAND_WIDTH_PX,
    )
    from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import (
        DispersionGeometry,
        find_zero_order_seeds_in_plane,
    )
    from astrometricslib.utilities import ConfigLoader

    configuration = ConfigLoader.load_spectroscopy_config(camera_name=camera_name)
    if tilt_degrees is not None:
        configuration = configuration.model_copy(update={"dispersion_angle_degrees": tilt_degrees})
    dispersion = DispersionGeometry.from_configuration(configuration)
    box_half_width = float(np.ceil(dispersion.extraction_radius))
    geometry = TrailGeometry(
        dispersion_vector=np.asarray(dispersion.dispersion_vector, dtype=np.float64),
        offset_px=dispersion.zero_order_offset_px,
        length_px=dispersion.expected_length_px,
        box_half_width_px=box_half_width,
        region_half_width_px=box_half_width + held_value(SKY_BAND_GAP_PX) + held_value(SKY_BAND_WIDTH_PX),
    )

    def find_zero_orders(plane: np.ndarray) -> list[tuple[float, float]]:
        """Find the zero orders of a 2-D spectral image, brightest first.

        Returns
        -------
        positions : `list` [`tuple` [`float`, `float`]]
            ``(x, y)`` of each zero order.
        """
        seeds = find_zero_order_seeds_in_plane(
            np.nan_to_num(np.asarray(plane, dtype=np.float64)), configuration
        )
        return [seed.position for seed in seeds]

    return geometry, find_zero_orders


def _geometry_with_measured_tilt(
    plane: np.ndarray, star_position: tuple[float, float], camera_name: str, configured: TrailGeometry
) -> TrailGeometry:
    """Turn the trail geometry to the tilt the brightest star's trail shows.

    The grating is never exactly square to the sensor (the Vega trail leans
    about 2 degrees, 30 pixels over its length), and one tilt serves every
    star of the stack. It is measured as spectroscopy measures it
    (`measure_trail_angle_degrees`). When no trail can be followed, the
    configured tilt is kept.

    Returns
    -------
    geometry : `TrailGeometry`
        The geometry with the measured tilt, or `configured`.
    """
    from astrometricslib._internal.drivers.fits_access import write_image
    from astrometricslib.foundation.paths import scratch_directory
    from astrometricslib.pipelines.stacking.processing.group_derotation import measure_trail_angle_degrees

    with tempfile.TemporaryDirectory(prefix="trail_tilt_", dir=scratch_directory()) as folder:
        path = os.path.join(folder, "provisional.fits")
        write_image(path, plane.astype(np.float32))
        angle, contrast = measure_trail_angle_degrees(path, star_position, camera_name)
    if contrast <= 0.0:
        return configured
    geometry, _ = trail_geometry_for_camera(camera_name, tilt_degrees=angle)
    logger.info("Trail tilt of the spectral stack: %.2f degrees.", angle)
    return geometry


def make_trail_chooser(
    images: list[np.ndarray], camera_name: str
) -> Callable[[np.ndarray], TrailGroupChoices | None]:
    """Make the function that chooses the groups of each trail.

    Parameters
    ----------
    images : `list` [`numpy.ndarray`]
        The stacked image of each group, as given to the combination.
    camera_name : `str`
        The camera that took the frames.

    Returns
    -------
    chooser : `Callable`
        The function `combine_exposure_group_images` takes as `trail_chooser`.
        It takes the provisional combined image (a plain per-pixel blend),
        finds its zero orders and returns the choices, or `None` when it
        finds none.
    """
    configured_geometry, find_zero_orders = trail_geometry_for_camera(camera_name)

    def chooser(provisional: np.ndarray) -> TrailGroupChoices | None:
        """Choose the groups of every trail found in the provisional image.

        Returns
        -------
        choices : `TrailGroupChoices` or `None`
            The choices, or `None` when the image holds no zero order.
        """
        plane = np.asarray(provisional)[0] if np.ndim(provisional) == 3 else np.asarray(provisional)
        positions = find_zero_orders(plane)
        if not positions:
            return None
        geometry = _geometry_with_measured_tilt(plane, positions[0], camera_name, configured_geometry)
        choices = choose_trail_groups([np.asarray(image) for image in images], positions, geometry)
        for star in choices.stars:
            logger.info(
                "Trail of the zero order at (%.0f, %.0f): peaks %s of full scale; groups used %s%s.",
                star.position[0],
                star.position[1],
                [round(peak, 2) for peak in star.peaks],
                [index for index, used in enumerate(star.used) if used],
                " (every group is above the limit; the lowest alone)" if star.all_above_limit else "",
            )
        return choices

    return chooser
