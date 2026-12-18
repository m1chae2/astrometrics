"""Say why a star of the target, inside the stack's field, has no light curve.

A photometry run loses stars at several points: the finder never sees a
saturated star, a close pair is merged into one source, a star has no net
light on the reference frame, every frame of a star is saturated, or its light
curve is too noisy to save. Each loss used to leave at most a count in the log.
This module gives every lost star one reason, with a short code and a plain
sentence, so nothing is dropped silently. The runner stores the reasons in a
notice row (see `record_quality.stars_without_light_curve_notice_measurement`)
and logs one line per code.

The reasons are only a report. They never change which stars are measured.

The codes, in the order the checks run:

``merged_into_brighter_neighbor``
    A brighter source lay within the aperture radius, so the two share one
    measuring circle and only the brighter one was measured.
``no_sky_position``
    The stack detected a named star that the library holds no sky position for.
``not_in_stack_detections``
    The stack's star finder did not list the star. When the star's position on
    the stack holds a flat saturated plateau, the sentence says so.
``beyond_brightest_cap``
    The stack's list is full (the astrometry step keeps only the brightest
    stars) and the star is not in it.
``no_trusted_sky_map``
    No session had a sky map that fits its stars, so no star was saved.
``saturated_every_frame``
    The star was saturated in every frame it was measured in.
``below_light_curve_snr``
    The light curve's signal-to-noise stayed under the saving floor.
``not_saved``
    The star was measured and reached the floor, but the save step left it out.
``no_signal_on_reference_frame``
    The star had no net light above the background on the reference frame.
``no_usable_points``
    The star was tracked but has no usable point.
``not_measured``
    No session measured the star (for example, no frame had a sky map).
"""

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from astrometricslib._internal.drivers.fits_access import collapse_to_2d, read_data
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.tuned_parameter import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.shared.quality.saturation import (
    SATURATION_MASK_FRACTION_OF_CEILING,
    find_saturation_plateau_ceiling,
)
from astrometricslib.pipelines.shared.star_catalog_queries import query_star_summaries
from astrometricslib.utilities.stack_labels import read_stack_wcs

logger = logging.getLogger(__name__)

__all__ = [
    "MISSING_STAR_CODES",
    "MissingStarReason",
    "StackSaturationProbe",
    "collect_missing_star_reasons",
    "count_by_code",
    "explain_missing_stars",
]

MISSING_STAR_CODES = (
    "merged_into_brighter_neighbor",
    "no_sky_position",
    "not_in_stack_detections",
    "beyond_brightest_cap",
    "no_trusted_sky_map",
    "saturated_every_frame",
    "below_light_curve_snr",
    "not_saved",
    "no_signal_on_reference_frame",
    "no_usable_points",
    "not_measured",
)
"""Every code a reason can carry, in the order the checks run."""

# gam Cas, the first star this report was built for, has a saturated plateau
# with an equal-area radius of about 6.8 px on its stack. 10 px covers that
# radius plus the catalog position's error. A plateau needs a few pixels: one
# or two pixels at the ceiling are a bright peak, not a saturated core.
SATURATION_NOTE_RADIUS_PX = TunedParameter(
    name="photometry.saturation_note_radius_px",
    default=10.0,
    unit="px",
    description="How far around a missing star's catalog position to look for a saturated core.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="PHO-D40",
)

SATURATION_NOTE_MINIMUM_PIXELS = 3
"""The fewest pixels at the plateau that count as a saturated core."""


@dataclass(frozen=True)
class MissingStarReason:
    """Why one star of the target has no light curve.

    Attributes
    ----------
    star_id : `str`
        The star's id in the library.
    name : `str`
        The star's familiar name, or its id when it has none.
    code : `str`
        One of `MISSING_STAR_CODES`.
    text : `str`
        A plain sentence that says why, with the numbers that decided it.
    magnitude : `float` or `None`
        The catalog magnitude, used to list the brightest stars first.
    """

    star_id: str
    name: str
    code: str
    text: str
    magnitude: float | None = None


class StackSaturationProbe:
    """Look for a saturated core at a position on the stack, reading it once.

    Parameters
    ----------
    read_pixels : `Callable` [[], `numpy.ndarray`]
        Reads the stack's pixels. It is called at most once, and only when a
        star is missing from the stack's detections.
    world_to_pixel : `Callable`
        Turns a sky position (degrees) into the stack's pixel position
        (x, y, zero based).
    """

    def __init__(
        self,
        read_pixels: Callable[[], np.ndarray],
        world_to_pixel: Callable[[float, float], tuple[float, float]],
    ) -> None:
        self._read_pixels = read_pixels
        self._world_to_pixel = world_to_pixel
        self._pixels: np.ndarray | None = None
        self._ceiling: float | None = None
        self._loaded = False

    def note_at(self, ra_deg: float, dec_deg: float) -> str | None:
        """Describe the saturated core at a sky position, if there is one.

        Parameters
        ----------
        ra_deg, dec_deg : `float`
            The star's catalog position, in degrees.

        Returns
        -------
        note : `str` or `None`
            ``"saturated core: N pixels at the limit"``, or `None` when the
            stack has no saturation plateau or the position holds fewer than
            `SATURATION_NOTE_MINIMUM_PIXELS` pixels at it.
        """
        if not self._loaded:
            pixels = np.asarray(self._read_pixels(), dtype=float)
            if pixels.ndim > 2:
                pixels = pixels[0]
            self._pixels = pixels
            self._ceiling = find_saturation_plateau_ceiling(pixels)
            self._loaded = True
        if self._pixels is None or self._ceiling is None:
            return None
        x_px, y_px = self._world_to_pixel(ra_deg, dec_deg)
        if not (np.isfinite(x_px) and np.isfinite(y_px)):
            return None
        radius = float(resolve(SATURATION_NOTE_RADIUS_PX).value)
        height, width = self._pixels.shape
        x_low, x_high = max(int(np.floor(x_px - radius)), 0), min(int(np.ceil(x_px + radius)) + 1, width)
        y_low, y_high = max(int(np.floor(y_px - radius)), 0), min(int(np.ceil(y_px + radius)) + 1, height)
        if x_low >= x_high or y_low >= y_high:
            return None
        window = self._pixels[y_low:y_high, x_low:x_high]
        rows, columns = np.mgrid[y_low:y_high, x_low:x_high]
        inside = (columns - x_px) ** 2 + (rows - y_px) ** 2 <= radius**2
        limit = self._ceiling * float(resolve(SATURATION_MASK_FRACTION_OF_CEILING).value)
        count = int(np.count_nonzero((window >= limit) & inside))
        if count < SATURATION_NOTE_MINIMUM_PIXELS:
            return None
        return f"saturated core: {count} pixels at the limit"


def explain_missing_stars(
    field_stars: Sequence[Any],
    *,
    stored_ids: set[str],
    kept_ids: set[str],
    detection_ids: set[str],
    detection_cap_reached: bool,
    without_position_ids: Sequence[str],
    merged_into: Mapping[str, str],
    no_signal_by_id: Mapping[str, float],
    states: Mapping[str, Any],
    signal_to_noise_by_id: Mapping[str, float],
    signal_to_noise_floor: float,
    every_solution_wrong: bool,
    saturation_probe: StackSaturationProbe | None,
) -> list[MissingStarReason]:
    """Give each lost star of the target a reason.

    Parameters
    ----------
    field_stars : `Sequence`
        The target's stars inside the stack's field: anything with ``id``,
        ``name``, ``ra_deg``, ``dec_deg`` and ``magnitude`` (a `StarSummary`).
    stored_ids : `set` [`str`]
        The ids of the stars that got a saved light curve.
    kept_ids : `set` [`str`]
        The ids of the run's star list after the blended sources were merged.
    detection_ids : `set` [`str`]
        The ids in the stack's detections table.
    detection_cap_reached : `bool`
        Whether the stack's detections hold as many stars as the astrometry
        step's limit allows.
    without_position_ids : `Sequence` [`str`]
        Named detections the library holds no position for. They are reported
        too, though they are not in ``field_stars``.
    merged_into : `Mapping` [`str`, `str`]
        The star each merged star was absorbed into.
    no_signal_by_id : `Mapping` [`str`, `float`]
        The net flux of each seed star that had none on the reference frame.
    states : `Mapping` [`str`, `Any`]
        The measured stars by id. Each has ``curve``, ``saturated_removed`` and
        ``reason``.
    signal_to_noise_by_id : `Mapping` [`str`, `float`]
        The best light-curve signal-to-noise of each measured star.
    signal_to_noise_floor : `float`
        The signal-to-noise a light curve needs to be saved.
    every_solution_wrong : `bool`
        Whether no session had a sky map that fits its stars.
    saturation_probe : `StackSaturationProbe` or `None`
        Reads the stack at a star's position; `None` leaves the note out.

    Returns
    -------
    reasons : `list` [`MissingStarReason`]
        One per lost star, the brightest first (a star with no magnitude
        first). A star in ``stored_ids`` has none.
    """
    candidates: dict[str, tuple[str, float | None, float | None, float | None]] = {}
    for star in field_stars:
        candidates[str(star.id)] = (str(star.name or star.id), star.ra_deg, star.dec_deg, star.magnitude)
    for identifier in without_position_ids:
        candidates.setdefault(identifier, (identifier, None, None, None))
    reasons: list[MissingStarReason] = []
    for star_id, (name, ra_deg, dec_deg, magnitude) in candidates.items():
        if star_id in stored_ids:
            continue
        code, text = _reason_for(
            star_id,
            ra_deg,
            dec_deg,
            kept_ids=kept_ids,
            detection_ids=detection_ids,
            detection_cap_reached=detection_cap_reached,
            without_position_ids=set(without_position_ids),
            merged_into=merged_into,
            no_signal_by_id=no_signal_by_id,
            states=states,
            signal_to_noise_by_id=signal_to_noise_by_id,
            signal_to_noise_floor=signal_to_noise_floor,
            every_solution_wrong=every_solution_wrong,
            saturation_probe=saturation_probe,
        )
        reasons.append(MissingStarReason(star_id, name, code, text, magnitude))
    reasons.sort(key=lambda reason: -99.0 if reason.magnitude is None else reason.magnitude)
    return reasons


def _reason_for(
    star_id: str,
    ra_deg: float | None,
    dec_deg: float | None,
    *,
    kept_ids: set[str],
    detection_ids: set[str],
    detection_cap_reached: bool,
    without_position_ids: set[str],
    merged_into: Mapping[str, str],
    no_signal_by_id: Mapping[str, float],
    states: Mapping[str, Any],
    signal_to_noise_by_id: Mapping[str, float],
    signal_to_noise_floor: float,
    every_solution_wrong: bool,
    saturation_probe: StackSaturationProbe | None,
) -> tuple[str, str]:
    """Pick the code and the sentence for one lost star.

    Parameters
    ----------
    star_id : `str`
        The star's id.
    ra_deg, dec_deg : `float` or `None`
        The star's catalog position, in degrees.
    kept_ids, detection_ids, detection_cap_reached, without_position_ids,
    merged_into, no_signal_by_id, states, signal_to_noise_by_id,
    signal_to_noise_floor, every_solution_wrong, saturation_probe
        As in `explain_missing_stars`.

    Returns
    -------
    code, text : `str`, `str`
        The reason's code and its plain sentence.
    """
    if star_id in merged_into:
        return (
            "merged_into_brighter_neighbor",
            f"a brighter source ({merged_into[star_id]}) lies within the aperture radius, so only that one "
            "was measured",
        )
    if star_id in without_position_ids:
        return "no_sky_position", "the stack detected it, but the library holds no sky position for it"
    state = states.get(star_id)
    if state is None and star_id not in kept_ids:
        note = None
        if saturation_probe is not None and ra_deg is not None and dec_deg is not None:
            note = saturation_probe.note_at(float(ra_deg), float(dec_deg))
        if note is not None:
            return "not_in_stack_detections", f"the stack's star finder did not list it ({note})"
        if star_id not in detection_ids and detection_cap_reached:
            return (
                "beyond_brightest_cap",
                "the stack's star list is full (the brightest stars only) and it is not in it",
            )
        return "not_in_stack_detections", "the stack's star finder did not list it"
    if state is not None:
        if every_solution_wrong:
            return "no_trusted_sky_map", "no session's sky map fits its stars, so no star was saved"
        if not len(state.curve) and state.saturated_removed:
            return (
                "saturated_every_frame",
                f"saturated in every frame it was measured in ({state.saturated_removed} frames)",
            )
        if signal_to_noise_by_id.get(star_id, 0.0) >= signal_to_noise_floor:
            return (
                "not_saved",
                "measured, and its light curve reaches the floor, but the save step left it out",
            )
        if star_id in signal_to_noise_by_id:
            return (
                "below_light_curve_snr",
                f"light-curve signal-to-noise {signal_to_noise_by_id[star_id]:.0f} is under the saving "
                f"floor of {signal_to_noise_floor:.0f}",
            )
        return "no_usable_points", state.reason or "the star has no usable point in any frame"
    if star_id in no_signal_by_id:
        return (
            "no_signal_on_reference_frame",
            f"no net light above the background on the reference frame (flux {no_signal_by_id[star_id]:.3g} "
            "per second)",
        )
    return "not_measured", "no session measured it"


def count_by_code(reasons: Sequence[MissingStarReason]) -> dict[str, int]:
    """Count the reasons of each code.

    Parameters
    ----------
    reasons : `Sequence` [`MissingStarReason`]
        The reasons.

    Returns
    -------
    counts : `dict` [`str`, `int`]
        The count of each code that occurs, in the order of
        `MISSING_STAR_CODES`.
    """
    counts = dict.fromkeys(MISSING_STAR_CODES, 0)
    for reason in reasons:
        counts[reason.code] += 1
    return {code: count for code, count in counts.items() if count}


def collect_missing_star_reasons(
    *,
    target_id: str,
    catalog_access: Any,
    stack_path: str,
    stack_shape: tuple[int, int],
    detections: Any,
    star_list: Any,
    analyzers: Sequence[Any],
    all_states: Sequence[Any],
    stored_ids: set[str],
    signal_to_noise_floor: float,
    every_solution_wrong: bool,
) -> list[MissingStarReason]:
    """Explain the target's lost stars inside the stack's field.

    The stars come from the library's star summaries of the target (one
    indexed query, no star record decoded). A star is inside the field when
    the stack's own sky map puts it inside the stack's pixels. A failure to
    read the catalog or the stack gives an empty list and is not an error:
    this is a report and never stops the run.

    Parameters
    ----------
    target_id : `str`
        The target's id.
    catalog_access : `Any`
        The catalog storage the star summaries are read from.
    stack_path : `str`
        The stack, whose sky map and pixels are read.
    stack_shape : `tuple` [`int`, `int`]
        The stack's width and height in pixels.
    detections : `astropy.table.QTable`
        The stack's detections table (its ``star_id`` column is read).
    star_list : `RunStarList`
        The run's star list, after the blended sources were merged.
    analyzers : `Sequence` [`VariabilityAnalyzer`]
        One per session.
    all_states : `Sequence` [`StarRunState`]
        Every measured star.
    stored_ids : `set` [`str`]
        The ids of the stars that got a light curve.
    signal_to_noise_floor : `float`
        The signal-to-noise a light curve needs to be saved.
    every_solution_wrong : `bool`
        Whether no session had a sky map that fits its stars.

    Returns
    -------
    reasons : `list` [`MissingStarReason`]
        One per lost star, brightest first.
    """
    stack_wcs = read_stack_wcs(stack_path)
    if stack_wcs is None:
        return []
    try:
        summaries = query_star_summaries(catalog_access, target_id=target_id, limit=None).items
    except (AttributeError, OSError, ValueError, KeyError) as error:
        logger.warning(
            "[%s] Could not list the target's stars to explain the missing ones: %s", target_id, error
        )
        return []
    width, height = stack_shape
    positioned = [star for star in summaries if star.ra_deg is not None and star.dec_deg is not None]
    field_stars: list[Any] = []
    if positioned:
        x_px, y_px = stack_wcs.all_world2pix(
            np.array([star.ra_deg for star in positioned], dtype=float),
            np.array([star.dec_deg for star in positioned], dtype=float),
            0,
        )
        for star, x_value, y_value in zip(positioned, x_px, y_px, strict=True):
            if 0 <= x_value <= width - 1 and 0 <= y_value <= height - 1:
                field_stars.append(star)

    def read_pixels() -> np.ndarray:
        """Read the stack's pixels as a 2-D array.

        Returns
        -------
        pixels : `numpy.ndarray`
            The stack's image, empty when it cannot be read.
        """
        data = read_data(stack_path)
        return np.zeros((0, 0)) if data is None else collapse_to_2d(data)

    def world_to_pixel(ra_deg: float, dec_deg: float) -> tuple[float, float]:
        """Turn a sky position into the stack's pixel position.

        Returns
        -------
        x_px, y_px : `float`, `float`
            Zero-based pixel position.
        """
        x_value, y_value = stack_wcs.all_world2pix([ra_deg], [dec_deg], 0)
        return float(x_value[0]), float(y_value[0])

    detection_ids = {str(value) for value in detections["star_id"]}
    cap = get_configuration().get_maximum_identified_stars()
    signal_to_noise: dict[str, float] = {}
    no_signal: dict[str, float] = {}
    for analyzer in analyzers:
        for star_id, value in analyzer.light_curve_signal_to_noise.items():
            signal_to_noise[star_id] = max(value, signal_to_noise.get(star_id, -np.inf))
        no_signal.update(analyzer.no_signal_on_reference)
    return explain_missing_stars(
        field_stars,
        stored_ids=stored_ids,
        kept_ids=set(star_list.library_ids),
        detection_ids=detection_ids,
        detection_cap_reached=bool(cap) and len(detection_ids) >= int(cap),
        without_position_ids=star_list.without_position_ids,
        merged_into=star_list.merged_into,
        no_signal_by_id=no_signal,
        states={state.star_id: state for state in all_states},
        signal_to_noise_by_id=signal_to_noise,
        signal_to_noise_floor=signal_to_noise_floor,
        every_solution_wrong=every_solution_wrong,
        saturation_probe=StackSaturationProbe(read_pixels, world_to_pixel),
    )
