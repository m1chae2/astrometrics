"""Finds each star's close neighbors and estimates their share of its light.

The pipeline no longer takes a neighbor's blurred light out of a star's
spectrum (`NEIGHBOR_WING_CORRECTION_IS_ON` is `False`). The correction code
stays in this file and in `neighbor_trail_deblending`, so it is easy to switch
back on. What the pipeline uses now is `estimate_neighbor_shares`, which
reports for every star with a neighbor a rough estimate of the neighbor's
share of the star's box light (`neighbor_share_estimate`).

This is the part of the neighbour-wing stage that knows about the pipeline. The
maths of the blur is in `neighbor_trail_deblending`, which works on plain
arrays. This file does what is left:

* It keeps the camera's stored blur profile, measured once from an isolated
  bright star (`load_cross_trail_blur`), so a pair of stars in a crowded image
  does not have to supply its own.
* It puts every star's streak into one frame where the spectrum always runs
  down the rows in the direction of increasing wavelength, however the camera
  is turned (`WorkingFrame`).
* It finds which stars have a neighbour close enough to matter, fits the
  stored blur to their band profiles, and removes each neighbour's light from
  the box flux (`correct_neighbor_wings`).

When the correction is run, the result for every star says what was done
("applied", or "skipped" and why) and, sample by sample, what share of the box
light was taken out, so a reader can see how large the correction was at each
wavelength.

What it does NOT do:

* It leaves a star alone when it has no neighbour within
  `MAXIMUM_NEIGHBOR_DISTANCE_PX` across the streak, when the fit is not
  trustworthy (see `neighbor_trail_deblending`), or when the extraction did not
  record the geometry it needs (the flare-mask extraction).
* Where a streak runs past the wavelengths the stored blur was measured over,
  the blur at the nearest measured wavelength is used.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from astrometricslib.foundation.camera_names import normalize_camera_name
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_bases import factor_for
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.neighbor_trail_deblending import (
    EmpiricalBlur,
    NeighborFit,
    build_band_profiles,
    fit_neighbor_amplitudes,
    neighbor_wing_flux,
    sky_aware_neighbor_wing_flux,
    subtract_neighbor_wings,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import (
    traced_aperture_half_widths_px,
)
from astrometricslib.utilities.robust_statistics import robust_sigma

_DATA_DIR = Path(__file__).parent.parent / "data"

# Whether the pipeline takes a neighbor's blurred light out of a star's
# spectrum. It is `False`: the correction is turned off. Derivation: model
# neighbors were injected beside real stars of M 13 and Albireo and the
# spectra were extracted again. Stars whose fit passed the 2% residual limit
# (`MAXIMUM_TRUSTED_RELATIVE_RESIDUAL`) had a median flux error of 0.725 with
# the correction and 0.694 without it on M 13 (0.518 and 0.462 on the held-out
# set), and the correction was better than none for only about a third of the
# injections. Setting this to `True` (and the configuration option
# `subtract_neighbor_wings` to `True`) brings the correction back.
NEIGHBOR_WING_CORRECTION_IS_ON = False

# A neighbour this far or nearer across the streak, in pixels, is fitted
# together with the star. The stored blur reaches 75 px either side, so a
# neighbour farther than 60 px would put its centre near the edge of what can
# be fitted, and its wing at the star is already tiny.
# It stands for a distance across the streak of many trail widths (60 on the
# reference setup, 15 × the trail width), so it follows the trail width the
# run measures.
MAXIMUM_NEIGHBOR_DISTANCE_PX = TunedParameter(
    name="spectroscopy.maximum_neighbor_distance_px",
    default=factor_for(60.0, RunBasis.TRAIL_WIDTH_PX),
    unit="× trail width",
    description="A neighbour this far or nearer across the streak is fitted together with the star.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="SPE-D48",
    basis=RunBasis.TRAIL_WIDTH_PX,
    reference_value=60.0,
)

# At most this many neighbors per star get their own position shift and are
# modeled in the stretch fit; the others are left out of the fit. Every
# neighbor's wing is still subtracted afterward, so the correction itself
# covers all of them. The fit's cost grows steeply with the number of fitted
# positions, and a faint neighbor adds almost nothing to the fit. Derivation:
# the neighbors are ranked by median box flux and the 8 brightest kept (the
# `cap8` run). On M 13 and Albireo (two images
# only), the set of stars with a reliable fit did not change, and no feature
# verdict flipped. Design estimate until more targets are measured.
MAXIMUM_FITTED_NEIGHBORS = TunedParameter(
    name="spectroscopy.maximum_fitted_neighbors",
    default=8,
    unit="count",
    description="The most neighbors per star that get their own shift in the stretch fit.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D27",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("M 13", "Albireo"),
)

# Two streaks are treated as the same star (for example a star listed twice),
# not as a neighbour, only when their zero orders are closer than this in BOTH
# directions: across the streak and along it. A streak this close across but
# with its zero order farther along is another star lying on top of the trail.
# It counts as a neighbour only when its zero-order dot is brighter than the
# star's own: a faint star on top of a bright trail reads the bright star's
# light, but the bright star is not hurt by the faint one.
# It stands for less than one trail width (3 on the reference setup, 0.77 ×
# the trail width), so it follows the trail width the run measures.
MINIMUM_NEIGHBOR_DISTANCE_PX = TunedParameter(
    name="spectroscopy.minimum_neighbor_distance_px",
    default=factor_for(3.0, RunBasis.TRAIL_WIDTH_PX),
    unit="× trail width",
    description=(
        "Two streaks are treated as the same star when their zero orders are closer than this "
        "both across and along the streak. A streak closer than this across but farther along "
        "is a neighbor only when its zero-order dot is brighter."
    ),
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="SPE-D48",
    basis=RunBasis.TRAIL_WIDTH_PX,
    reference_value=3.0,
)

# The share of a star's samples that a neighbour's streak must run alongside
# for the neighbour to count. A streak that only touches the star's end
# leaves most of the spectrum unaffected.
MINIMUM_OVERLAP_FRACTION = TunedParameter(
    name="spectroscopy.minimum_overlap_fraction",
    default=0.5,
    unit="fraction",
    description="The share of a star's samples a neighbour's streak must run alongside to count.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="SPE-D48",
)

# What the status of a star that has no neighbour, and so was not corrected,
# is called. The pipeline records nothing for these stars.
STATUS_NOT_NEEDED = "not needed"
STATUS_APPLIED = "applied"

# What the status of a star that has a neighbor is called while the correction
# is turned off. The spectrum is left as it was read.
STATUS_NOT_APPLIED_TURNED_OFF = "not applied: the correction is turned off"

# How far along and across the image, in pixels, the scatter of the sky is
# measured around a star for the neighbor-share estimate. The window is wide
# enough to hold many sky pixels and narrow enough to stay near the star. The
# blur reaches 75 px either side, so the cross window matches it. Not varied.
_SKY_SCATTER_HALF_LENGTH_PX = TunedParameter(
    name="spectroscopy.sky_scatter_half_length_px",
    default=100,
    unit="px",
    description="Half-length of the sky box used to measure scatter for the neighbor-share estimate.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="SPE-D48",
)
# It stands for how far the blur of a star reaches on each side of its streak
# (75 on the reference setup, 19 × the trail width), so it follows the trail
# width the run measures.
_SKY_SCATTER_HALF_WIDTH_PX = TunedParameter(
    name="spectroscopy.sky_scatter_half_width_px",
    default=factor_for(75, RunBasis.TRAIL_WIDTH_PX),
    unit="× trail width",
    description="Half-width of the sky box used to measure scatter for the neighbor-share estimate.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="SPE-D48",
    basis=RunBasis.TRAIL_WIDTH_PX,
    reference_value=75,
)

# The zero-order dot is measured in a 7 by 7 pixel box (half-width 3), about
# twice the star's width on the reference setup, so the box holds nearly all
# the dot's light. The sky is the median of the 21 by 21 box around it (half-
# width 10), large enough that the dot and the trail cover a small part of it.
# They are used only to tell which of two stars lying on the same trail has the
# brighter dot. Not varied.
_ZERO_ORDER_BOX_HALF_WIDTH_PX = 3
_ZERO_ORDER_SKY_HALF_WIDTH_PX = 10


@dataclass(frozen=True)
class StoredCrossTrailBlur:
    """A camera's stored blur profile and where it came from.

    Attributes
    ----------
    blur : `EmpiricalBlur`
        The measured blur.
    band_edges_px : `numpy.ndarray`
        Where the bands the blur was measured in begin and end, in pixels along
        the streak from the zero-order star. Consecutive bands share an edge.
    camera_name : `str`
        The camera the blur was measured with.
    source : `str`
        A sentence saying what star, night and frames it was measured from.
    focuser_temperature_c : `float` or `None`
        The focuser temperature at the time, in degrees Celsius.
    """

    blur: EmpiricalBlur
    band_edges_px: np.ndarray
    camera_name: str
    source: str
    focuser_temperature_c: float | None


@dataclass(frozen=True)
class StarTrace:
    """What the correction needs to know about one extracted star.

    Attributes
    ----------
    x_px, y_px : `numpy.ndarray`
        Where each sample of the spectrum was measured on the image.
    distance_px : `numpy.ndarray`
        How far along the streak each sample is from the zero-order star.
    box_flux : `numpy.ndarray`
        The box flux at each sample (raw counts, sky already taken out).
    box_half_width_px : `numpy.ndarray`
        Half the width of the box that measured each sample.
    zero_order_x_px, zero_order_y_px : `float`
        Where the extraction placed the zero-order star.
    """

    x_px: np.ndarray
    y_px: np.ndarray
    distance_px: np.ndarray
    box_flux: np.ndarray
    box_half_width_px: np.ndarray
    zero_order_x_px: float
    zero_order_y_px: float


@dataclass(frozen=True)
class NeighborWingOutcome:
    """What the correction did for one star.

    Attributes
    ----------
    status : `str`
        `STATUS_NOT_NEEDED`, `STATUS_APPLIED`, or "skipped: " and the reason.
    corrected_flux : `numpy.ndarray` or `None`
        The box flux with the neighbours' light removed, only when applied.
    wing_fraction : `numpy.ndarray` or `None`
        The share of the box light taken out at each sample, only when applied.
    fit : `NeighborFit` or `None`
        The fit, when one was made.
    """

    status: str
    corrected_flux: np.ndarray | None = None
    wing_fraction: np.ndarray | None = None
    fit: NeighborFit | None = None


@dataclass(frozen=True)
class NeighborShare:
    """The rough neighbor-share estimate for one star.

    Attributes
    ----------
    share_estimate : `float` or `None`
        The estimated ratio of the neighbors' light in the star's box to the
        box light (`neighbor_share_estimate`). `None` when the star has no
        neighbor, or when no blur profile is stored for the camera.
    overlap_count : `int`
        How many neighbors have a streak that runs alongside this star's
        within `MAXIMUM_NEIGHBOR_DISTANCE_PX`. 0 when there is none.
    """

    share_estimate: float | None
    overlap_count: int


@dataclass(frozen=True)
class WorkingFrame:
    """A way of laying the image so spectra run down the rows.

    Attributes
    ----------
    is_transposed : `bool`
        `True` when the spectrum runs left to right, so the image is
        turned on its side.
    is_flipped : `bool`
        `True` when wavelength falls with the row number, so the rows are
        reversed.
    along_length : `int`
        How many rows the laid-out image has.
    """

    is_transposed: bool
    is_flipped: bool
    along_length: int

    def image(self, plane: np.ndarray) -> np.ndarray:
        """Lay the image out in this frame.

        Parameters
        ----------
        plane : `numpy.ndarray`
            The image as it came off the camera.

        Returns
        -------
        image : `numpy.ndarray`
            The image with rows running along the streaks.
        """
        image = plane.T if self.is_transposed else plane
        return image[::-1] if self.is_flipped else image

    def coordinates(self, x_px: np.ndarray, y_px: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Turn image positions into positions along and across the streak.

        Parameters
        ----------
        x_px, y_px : `numpy.ndarray`
            Positions on the image as it came off the camera.

        Returns
        -------
        along_px, cross_px : `tuple` [`numpy.ndarray`, `numpy.ndarray`]
            The row and column in the laid-out image.
        """
        along = np.asarray(x_px if self.is_transposed else y_px, dtype=float)
        cross = np.asarray(y_px if self.is_transposed else x_px, dtype=float)
        if self.is_flipped:
            along = (self.along_length - 1) - along
        return along, cross


def working_frame_for(dispersion_vector: tuple[float, float], plane_shape: tuple[int, int]) -> WorkingFrame:
    """Choose how to lay the image out for a dispersion direction.

    Parameters
    ----------
    dispersion_vector : `tuple` [`float`, `float`]
        The direction the spectrum runs on the image, as (x, y).
    plane_shape : `tuple` [`int`, `int`]
        The image's shape, (rows, columns).

    Returns
    -------
    frame : `WorkingFrame`
        The frame in which the spectrum runs down the rows, wavelength rising.
    """
    vx, vy = float(dispersion_vector[0]), float(dispersion_vector[1])
    is_transposed = abs(vx) > abs(vy)
    step = vx if is_transposed else vy
    return WorkingFrame(
        is_transposed=is_transposed,
        is_flipped=step < 0,
        along_length=plane_shape[1] if is_transposed else plane_shape[0],
    )


def load_cross_trail_blur(camera_name: str) -> StoredCrossTrailBlur | None:
    """Read the stored blur profile for a camera, if one exists.

    Parameters
    ----------
    camera_name : `str`
        The camera's name.

    Returns
    -------
    stored : `StoredCrossTrailBlur` or `None`
        The stored blur, or `None` when none has been derived for this camera.
    """
    wanted = normalize_camera_name(camera_name)
    for path in sorted(_DATA_DIR.glob("cross_trail_blur_*.json")):
        record = json.loads(path.read_text())
        if normalize_camera_name(record["camera_name"]) == wanted:
            edges = np.array(record["band_edges_px"], dtype=float)
            profiles = np.array(record["profiles"], dtype=float)
            blur = EmpiricalBlur(
                offsets_px=np.array(record["offsets_px"], dtype=float),
                profiles=profiles,
                band_positions_px=0.5 * (edges[:-1] + edges[1:]) - 0.5,
            )
            return StoredCrossTrailBlur(
                blur=blur,
                band_edges_px=edges,
                camera_name=record["camera_name"],
                source=record["source"],
                focuser_temperature_c=record.get("focuser_temperature_c"),
            )
    return None


def cross_trail_blur_record(
    blur: EmpiricalBlur,
    band_edges_px: np.ndarray,
    camera_name: str,
    source: str,
    focuser_temperature_c: float | None,
) -> dict[str, object]:
    """Put a measured blur into the form that is stored on disk.

    Parameters
    ----------
    blur : `EmpiricalBlur`
        The blur measured on an isolated star.
    band_edges_px : `numpy.ndarray`
        Where its bands begin and end, along the streak from the zero order.
    camera_name : `str`
        The camera the blur was measured with.
    source : `str`
        A sentence saying what star, night and frames it was measured from.
    focuser_temperature_c : `float` or `None`
        The focuser temperature at the time, in degrees Celsius.

    Returns
    -------
    record : `dict`
        A record that `json.dumps` can write and `load_cross_trail_blur` reads.
    """
    return {
        "camera_name": camera_name,
        "source": source,
        "focuser_temperature_c": focuser_temperature_c,
        "band_edges_px": [float(edge) for edge in band_edges_px],
        "offsets_px": [float(offset) for offset in blur.offsets_px],
        "profiles": [[round(float(value), 8) for value in row] for row in blur.profiles],
    }


def box_half_widths_px(
    trail_width_px: list[float] | None, extraction_radius: int, sample_count: int
) -> np.ndarray:
    """Work out half the width of the box that measured each sample.

    The traced extraction reads a box that reaches `h` pixels either side of
    the trail's centre pixel, where `h` is 2.5 times the trail width smoothed
    over many steps (at least 1; see `traced_aperture_half_widths_px`), and
    falls back to the configured radius where the trail was not found (a
    width of 0). The untraced extraction always reads the configured radius.
    A box of `h` pixels either side of the centre pixel has its edges
    `h + 0.5` from its centre.

    Parameters
    ----------
    trail_width_px : `list` [`float`] or `None`
        The fitted trail width at each sample, in pixels, or `None` for an
        untraced extraction.
    extraction_radius : `int`
        The configured box radius, in pixels.
    sample_count : `int`
        How many samples there are.

    Returns
    -------
    half_widths : `numpy.ndarray`
        Half the box width at each sample, in pixels.
    """
    if trail_width_px is None:
        return np.full(sample_count, extraction_radius + 0.5)
    return traced_aperture_half_widths_px(trail_width_px, float(extraction_radius)) + 0.5


def star_trace_from_result(result: dict[str, Any]) -> StarTrace | None:
    """Build a star's trace from its extraction result.

    Parameters
    ----------
    result : `dict`
        One star's result from `SpectroscopyPipeline._process_single_star`.

    Returns
    -------
    trace : `StarTrace` or `None`
        The trace, or `None` when the result does not carry the geometry the
        extraction used (for example the flare-mask extraction).
    """
    required = ("distances_from_zero_order_px", "base_position_px", "dispersion_vector", "intensities")
    if any(result.get(key) is None for key in required):
        return None
    distances = np.asarray(result["distances_from_zero_order_px"], dtype=float)
    intensities = np.asarray(result["intensities"], dtype=float)
    base_x, base_y = (float(value) for value in result["base_position_px"])
    vx, vy = (float(value) for value in result["dispersion_vector"])
    centreline = result.get("trail_centerline_px")
    offsets = np.zeros(distances.size) if centreline is None else np.asarray(centreline, dtype=float)
    # The traced extraction moves each box off the nominal line along the
    # perpendicular (-vy, vx) by the centreline offset.
    x_px = base_x + distances * vx - vy * offsets
    y_px = base_y + distances * vy + vx * offsets
    return StarTrace(
        x_px=x_px,
        y_px=y_px,
        distance_px=distances,
        box_flux=intensities,
        # The reading keeps the half-widths it computed; an older result is
        # given them here, the same way.
        box_half_width_px=(
            np.asarray(result["box_half_widths_px"], dtype=float)
            if result.get("box_half_widths_px") is not None
            else box_half_widths_px(
                result.get("trail_width_px"),
                int(result.get("extraction_radius") or 0),
                distances.size,
            )
        ),
        zero_order_x_px=base_x,
        zero_order_y_px=base_y,
    )


def correct_neighbor_wings(
    plane: np.ndarray,
    traces: list[StarTrace | None],
    stored: StoredCrossTrailBlur | None,
    dispersion_vector: tuple[float, float],
    neighbor_only: Sequence[bool] | None = None,
) -> list[NeighborWingOutcome]:
    """Take each star's neighbours' blurred light out of its box flux.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The image the spectra were extracted from.
    traces : `list` [`StarTrace` or `None`]
        One trace per extracted star, in a fixed order; `None` for a star
        whose geometry is not known.
    stored : `StoredCrossTrailBlur` or `None`
        The camera's stored blur, or `None` when there is none.
    dispersion_vector : `tuple` [`float`, `float`]
        The direction the spectra run on the image, as (x, y). Used to lay
        the image out with wavelength rising down the rows.
    neighbor_only : `Sequence` [`bool`], optional
        One flag per trace. A star flagged `True` is used as a neighbor of
        the other stars but is not corrected itself, and gets the outcome
        `STATUS_NOT_NEEDED`. Left out, every star is corrected.

    Returns
    -------
    outcomes : `list` [`NeighborWingOutcome`]
        One outcome per trace, in the same order.
    """
    frame = working_frame_for(dispersion_vector, plane.shape)
    working_image = frame.image(plane)
    placed = [_place_trace(frame, working_image, trace) for trace in traces]
    outcomes = []
    for target_index, target in enumerate(placed):
        if neighbor_only is not None and neighbor_only[target_index]:
            outcomes.append(NeighborWingOutcome(STATUS_NOT_NEEDED))
            continue
        if target is None:
            outcomes.append(NeighborWingOutcome("skipped: the extraction did not record its geometry"))
            continue
        neighbors = _find_neighbors(placed, target_index)
        if not neighbors:
            outcomes.append(NeighborWingOutcome(STATUS_NOT_NEEDED))
        elif stored is None:
            outcomes.append(NeighborWingOutcome("skipped: no blur profile is stored for this camera"))
        else:
            outcomes.append(_correct_one_star(working_image, target, neighbors, stored))
    return outcomes


def _find_neighbors(
    placed: list[_PlacedTrace | None], target_index: int
) -> list[tuple[_PlacedTrace, np.ndarray]]:
    """List the stars whose streaks run alongside one star's streak.

    A star counts as a neighbor when its streak covers at least
    `MINIMUM_OVERLAP_FRACTION` of the star's samples and its median distance
    across the streak is at most `MAXIMUM_NEIGHBOR_DISTANCE_PX`. A streak
    closer than `MINIMUM_NEIGHBOR_DISTANCE_PX` across is skipped as the same
    star when its zero order is also closer than that along the streak (a
    star listed twice). With its zero order farther along, it is another star
    lying on top of this star's trail, and it counts only when its zero-order
    dot is brighter than this star's own. A faint star on top of a bright
    trail reads the bright star's light, but the bright star is not hurt by
    the faint one, and the faint star's box flux is mostly the bright star's
    own light.

    Parameters
    ----------
    placed : `list` [`_PlacedTrace` or `None`]
        Every star's placed trace; `None` for a star with no known geometry.
    target_index : `int`
        Which star to find the neighbors of.

    Returns
    -------
    neighbors : `list` [`tuple` [`_PlacedTrace`, `numpy.ndarray`]]
        Each neighbor with its cross-streak offset from the star at every
        sample (not a number where the neighbor's streak does not reach).
    """
    minimum_overlap_fraction = resolve(MINIMUM_OVERLAP_FRACTION).value
    minimum_neighbor_distance_px = resolve(MINIMUM_NEIGHBOR_DISTANCE_PX).value
    maximum_neighbor_distance_px = resolve(MAXIMUM_NEIGHBOR_DISTANCE_PX).value
    target = placed[target_index]
    neighbors = []
    for other_index, other in enumerate(placed):
        if other_index == target_index or other is None:
            continue
        cross_at_target = np.interp(
            target.along_px, other.along_px, other.cross_px, left=np.nan, right=np.nan
        )
        offset = cross_at_target - target.cross_px
        covered = np.isfinite(offset)
        if covered.mean() < minimum_overlap_fraction:
            continue
        median_offset = float(np.median(offset[covered]))
        if abs(median_offset) > maximum_neighbor_distance_px:
            continue
        if abs(median_offset) < minimum_neighbor_distance_px:
            if abs(other.zero_order_along_px - target.zero_order_along_px) < minimum_neighbor_distance_px:
                continue
            if not other.zero_order_flux > target.zero_order_flux:
                continue
        neighbors.append((other, offset))
    return neighbors


def neighbor_share_estimate(
    stored_blur: EmpiricalBlur,
    target: _PlacedTrace,
    neighbors: list[tuple[_PlacedTrace, np.ndarray]],
    sky_scatter_px: float,
) -> float | None:
    """Estimate how much of a star's box light is its neighbors' light.

    The stored blur (not stretched) gives the share of each neighbor's light
    that lands in the star's box. The sky level the extractor took off with
    the strips beside the box is taken out of that (see
    `sky_aware_neighbor_wing_flux`). The result is that light summed over
    the spectrum, divided by the star's positive box flux summed over the
    spectrum.

    This is an estimated ratio, not a true fraction. It can be above 1, and
    below 0 where the sky level taken off is larger than the neighbor's light.
    It is only a rough guide: the stored blur is not fitted to this image,
    and nothing here has been checked for a star near the image edge.

    Parameters
    ----------
    stored_blur : `EmpiricalBlur`
        The camera's stored blur.
    target : `_PlacedTrace`
        The star.
    neighbors : `list` [`tuple` [`_PlacedTrace`, `numpy.ndarray`]]
        The neighbors, each with its cross-streak offset from the star at
        every sample.
    sky_scatter_px : `float`
        The scatter of single pixels of sky near the star, in the units of
        the box flux.

    Returns
    -------
    estimate : `float` or `None`
        The estimated ratio, or `None` when there is no neighbor or the star
        has no positive box flux.
    """
    box_flux = np.asarray(target.trace.box_flux, dtype=float)
    positive_box_flux = float(np.nansum(np.clip(box_flux, 0.0, None)))
    if not neighbors or positive_box_flux <= 0.0:
        return None
    wing_total = 0.0
    for other, offset in neighbors:
        neighbor_trace = other.trace
        neighbor_flux = np.interp(
            target.along_px, other.along_px, neighbor_trace.box_flux, left=0.0, right=0.0
        )
        neighbor_half_width = np.interp(
            target.along_px,
            other.along_px,
            neighbor_trace.box_half_width_px,
            left=neighbor_trace.box_half_width_px[0],
            right=neighbor_trace.box_half_width_px[-1],
        )
        wing_flux = sky_aware_neighbor_wing_flux(
            stored_blur,
            1.0,
            target.trace.distance_px,
            neighbor_flux,
            neighbor_half_width,
            np.where(np.isfinite(offset), offset, 0.0),
            target.trace.box_half_width_px,
            sky_scatter_px,
        )
        wing_total += float(np.nansum(wing_flux))
    return wing_total / positive_box_flux


def _sky_scatter_near(working_image: np.ndarray, target: _PlacedTrace) -> float:
    """Measure the scatter of single sky pixels around a star.

    Parameters
    ----------
    working_image : `numpy.ndarray`
        The image laid out with the spectra running down the rows.
    target : `_PlacedTrace`
        The star.

    Returns
    -------
    scatter : `float`
        1.4826 times the median absolute deviation of the pixels in a window
        around the middle of the star's streak.
    """
    row = int(np.median(target.along_px))
    column = int(np.median(target.cross_px))
    window = working_image[
        max(row - resolve(_SKY_SCATTER_HALF_LENGTH_PX).value, 0) : row
        + resolve(_SKY_SCATTER_HALF_LENGTH_PX).value,
        max(column - resolve(_SKY_SCATTER_HALF_WIDTH_PX).value, 0) : column
        + resolve(_SKY_SCATTER_HALF_WIDTH_PX).value
        + 1,
    ]
    return robust_sigma(window)


def estimate_neighbor_shares(
    plane: np.ndarray,
    traces: list[StarTrace | None],
    stored: StoredCrossTrailBlur | None,
    dispersion_vector: tuple[float, float],
    neighbor_only: Sequence[bool] | None = None,
) -> list[NeighborShare]:
    """Count each star's neighbors and estimate their share of its box light.

    Changes nothing in the spectra.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The image the spectra were extracted from.
    traces : `list` [`StarTrace` or `None`]
        One trace per extracted star, in a fixed order; `None` for a star
        whose geometry is not known.
    stored : `StoredCrossTrailBlur` or `None`
        The camera's stored blur, or `None` when there is none.
    dispersion_vector : `tuple` [`float`, `float`]
        The direction the spectra run on the image, as (x, y).
    neighbor_only : `Sequence` [`bool`], optional
        One flag per trace. A star flagged `True` is used as a neighbor of
        the other stars but gets no estimate of its own.

    Returns
    -------
    shares : `list` [`NeighborShare`]
        One per trace, in the same order. A star with no known geometry, or
        flagged neighbor-only, gets no estimate and a count of 0.
    """
    frame = working_frame_for(dispersion_vector, plane.shape)
    working_image = frame.image(plane)
    placed = [_place_trace(frame, working_image, trace) for trace in traces]
    shares = []
    for target_index, target in enumerate(placed):
        if target is None or (neighbor_only is not None and neighbor_only[target_index]):
            shares.append(NeighborShare(None, 0))
            continue
        neighbors = _find_neighbors(placed, target_index)
        if not neighbors or stored is None:
            shares.append(NeighborShare(None, len(neighbors)))
            continue
        estimate = neighbor_share_estimate(
            stored.blur, target, neighbors, _sky_scatter_near(working_image, target)
        )
        shares.append(NeighborShare(estimate, len(neighbors)))
    return shares


@dataclass(frozen=True)
class _PlacedTrace:
    """A star's trace, with its samples placed in the laid-out image.

    Attributes
    ----------
    trace : `StarTrace`
        The star's trace.
    along_px, cross_px : `numpy.ndarray`
        Each sample's row and column in the laid-out image.
    zero_order_along_px : `float`
        The row of the zero-order star in the laid-out image.
    zero_order_flux : `float`
        The light of the zero-order dot: the sum of a small box around it,
        less the local sky (see `_zero_order_flux`).
    """

    trace: StarTrace
    along_px: np.ndarray
    cross_px: np.ndarray
    zero_order_along_px: float
    zero_order_flux: float


def _zero_order_flux(working_image: np.ndarray, row: float, column: float) -> float:
    """Measure the light of a star's zero-order dot.

    Parameters
    ----------
    working_image : `numpy.ndarray`
        The image laid out with the spectra running down the rows.
    row, column : `float`
        Where the zero-order star sits in the laid-out image.

    Returns
    -------
    flux : `float`
        The sum of the box of half-width `_ZERO_ORDER_BOX_HALF_WIDTH_PX` around
        the dot, less the median of the larger box of half-width
        `_ZERO_ORDER_SKY_HALF_WIDTH_PX` for each pixel. Both boxes are cut at
        the image edge. 0.0 when the dot is off the image.
    """
    center_row, center_column = round(row), round(column)

    def cut(half_width: int) -> np.ndarray:
        """Cut a square box around the dot, clipped to the image.

        Returns
        -------
        box : `numpy.ndarray`
            The pixels of the box.
        """
        return working_image[
            max(center_row - half_width, 0) : center_row + half_width + 1,
            max(center_column - half_width, 0) : center_column + half_width + 1,
        ]

    dot_box = cut(_ZERO_ORDER_BOX_HALF_WIDTH_PX)
    if dot_box.size == 0:
        return 0.0
    sky_per_pixel = float(np.nanmedian(cut(_ZERO_ORDER_SKY_HALF_WIDTH_PX)))
    return float(np.nansum(dot_box) - sky_per_pixel * dot_box.size)


def _place_trace(
    frame: WorkingFrame, working_image: np.ndarray, trace: StarTrace | None
) -> _PlacedTrace | None:
    """Put a trace's samples into the laid-out image.

    Parameters
    ----------
    frame : `WorkingFrame`
        How the image was laid out.
    working_image : `numpy.ndarray`
        The image laid out with the spectra running down the rows.
    trace : `StarTrace` or `None`
        The trace, or `None` when the star has no known geometry.

    Returns
    -------
    placed : `_PlacedTrace` or `None`
        The placed trace, or `None` when there was no trace.
    """
    if trace is None:
        return None
    along, cross = frame.coordinates(trace.x_px, trace.y_px)
    zero_along, zero_cross = frame.coordinates(
        np.array([trace.zero_order_x_px]), np.array([trace.zero_order_y_px])
    )
    flux = _zero_order_flux(working_image, float(zero_along[0]), float(zero_cross[0]))
    return _PlacedTrace(trace, along, cross, float(zero_along[0]), flux)


def brightest_neighbor_indices(
    neighbor_box_fluxes: Sequence[np.ndarray], maximum: int | None = None
) -> list[int]:
    """Pick which neighbors get their own position shift in the fit.

    Parameters
    ----------
    neighbor_box_fluxes : `Sequence` [`numpy.ndarray`]
        The box flux of each neighbor along its streak.
    maximum : `int`, optional
        How many neighbors to keep.

    Returns
    -------
    indices : `list` [`int`]
        The positions of the brightest neighbors (by median absolute box
        flux), in their original order. All of them when there are no more
        than `maximum`.
    """
    if maximum is None:
        maximum = resolve(MAXIMUM_FITTED_NEIGHBORS).value
    count = len(neighbor_box_fluxes)
    if count <= maximum:
        return list(range(count))
    brightness = np.array([float(np.nanmedian(np.abs(flux))) for flux in neighbor_box_fluxes])
    brightness = np.nan_to_num(brightness, nan=-np.inf)
    return sorted(np.argsort(-brightness, kind="stable")[:maximum].tolist())


def _correct_one_star(
    working_image: np.ndarray,
    target: _PlacedTrace,
    neighbors: list[tuple[_PlacedTrace, np.ndarray]],
    stored: StoredCrossTrailBlur,
) -> NeighborWingOutcome:
    """Fit the stored blur to one star and its neighbours; subtract them.

    Parameters
    ----------
    working_image : `numpy.ndarray`
        The image laid out with the spectra running down the rows.
    target : `_PlacedTrace`
        The star to correct.
    neighbors : `list` [`tuple` [`_PlacedTrace`, `numpy.ndarray`]]
        The neighbouring stars, each with its cross-streak offset from the
        star at every sample.
    stored : `StoredCrossTrailBlur`
        The stored blur.

    Returns
    -------
    outcome : `NeighborWingOutcome`
        What was done.
    """
    edges = np.round(target.zero_order_along_px + stored.band_edges_px).astype(int)
    half_width = int(stored.blur.offsets_px[-1])
    if edges[0] < 0 or edges[-1] > working_image.shape[0]:
        return NeighborWingOutcome("skipped: the blur's bands fall off the image")

    rows = np.arange(working_image.shape[0], dtype=float)
    reference_cross = np.interp(rows, target.along_px, target.cross_px)
    band_cross = reference_cross[edges[0] : edges[-1]]
    if band_cross.min() - half_width < 0 or band_cross.max() + half_width >= working_image.shape[1]:
        return NeighborWingOutcome("skipped: too close to the edge of the image to fit the blur")

    offsets, profiles, band_positions = build_band_profiles(
        working_image, True, reference_cross, edges, target.zero_order_along_px, half_width_px=half_width
    )
    outer = np.concatenate([profiles[:, :10], profiles[:, -10:]], axis=1)
    noise_floor = max(robust_sigma(outer), 1e-9)
    fitted = brightest_neighbor_indices([other.trace.box_flux for other, _ in neighbors])
    star_offsets = np.array([0.0, *[float(np.nanmedian(neighbors[index][1])) for index in fitted]])
    fit = fit_neighbor_amplitudes(stored.blur, offsets, profiles, band_positions, star_offsets, noise_floor)
    if not fit.is_reliable:
        return NeighborWingOutcome(
            f"skipped: the blur did not fit well enough ({100 * fit.relative_residual:.1f}% of the peak "
            f"left over, stretch {fit.dilation:.2f})",
            fit=fit,
        )

    wing_fluxes = []
    cumulative_light_cache: dict = {}
    for other, offset in neighbors:
        neighbor_trace = other.trace
        neighbor_flux = np.interp(
            target.along_px, other.along_px, neighbor_trace.box_flux, left=0.0, right=0.0
        )
        neighbor_half_width = np.interp(
            target.along_px,
            other.along_px,
            neighbor_trace.box_half_width_px,
            left=neighbor_trace.box_half_width_px[0],
            right=neighbor_trace.box_half_width_px[-1],
        )
        wing_fluxes.append(
            neighbor_wing_flux(
                stored.blur,
                fit.dilation,
                target.trace.distance_px,
                np.nan_to_num(neighbor_flux),
                neighbor_half_width,
                np.where(np.isfinite(offset), offset, 0.0),
                target.trace.box_half_width_px,
                np.zeros(target.trace.distance_px.size),
                cumulative_light_cache,
            )
        )
    corrected, fraction = subtract_neighbor_wings(target.trace.box_flux, wing_fluxes)
    return NeighborWingOutcome(STATUS_APPLIED, corrected_flux=corrected, wing_fraction=fraction, fit=fit)
