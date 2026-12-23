"""Purpose: Read a camera's light frames and their stored measurements.

Description: Reads what the capture analysis and the performance envelope
need from the science library and from the recorded Ekos sessions, and
shapes it into plain data. This is Foundation code, so the Control analyses
and Planning can both call it.

A frame belongs to the equipment in use when its telescope and camera names
match the active ones. The camera may be spelled several ways (the FITS
header's name, the library's record name), so every spelling its profile
knows is accepted. Frames of other equipment are left out, which is how a
change of equipment starts the capture history afresh.

The frame record supplies when and how a frame was taken. Everything that was
measured on the pixels (star width, star shape, saturated pixels, background)
is read from the stored quality measurements with
`astrometrics.quality.records.query`, never from the frame record's
`measurements` object. Each metric is pinned to
the definition version this code was written for (`PINNED_FRAME_METRICS`). A
stored row of another version is not used, so the frame shows that value as
missing; remeasuring the frames brings it back (issue #95).
"""

import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from astrometricslib import Target
from astrometricslib.arguments import observing_night_id
from astrometricslib.parameters import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from astrometricslib.reports import MeasurementStatus, SubjectLevel
from wayfindinglib.analytics.camera_profiles import profile_for_name
from wayfindinglib.analytics.performance_envelope import (
    MINIMUM_ATTEMPTS_PER_NIGHT,
    MINIMUM_BASELINE_SESSIONS,
    MINIMUM_FRAMES_PER_NIGHT,
)
from wayfindinglib.analytics.star_definitions import (
    EARLIER_STAR_DEFINITION,
    PRESENT_STAR_DEFINITION,
    definition_with_enough,
)
from wayfindinglib.models.session.capture_frame import CaptureFrame
from wayfindinglib.models.session.ekos_session import EkosCapture, EkosSessionContext

if TYPE_CHECKING:
    from wayfindinglib.analytics.night_index import NightFrame

STAR_WIDTH_METRIC = "frame.star_width_moffat_arcsec"
"""Star width (FWHM), in arcseconds, one row per frame."""

STAR_ELONGATION_METRIC = "frame.star_elongation"
"""Long axis over short axis of the stars (1 is round), one row per frame."""

SATURATED_FRACTION_METRIC = "frame.saturated_pixel_fraction"
"""Share of the frame's pixels at or above the camera's saturation level."""

BACKGROUND_METRIC = "frame.background_level_adu"
"""Median pixel value of the frame, in ADU."""

PINNED_FRAME_METRICS = {
    STAR_WIDTH_METRIC: PRESENT_STAR_DEFINITION,
    STAR_ELONGATION_METRIC: PRESENT_STAR_DEFINITION,
    SATURATED_FRACTION_METRIC: 1,
    BACKGROUND_METRIC: 1,
}
"""The metrics read for each frame, and the version each is pinned to.

The versions are those registered in `astrometricslib` when this code was
written. A test fails when the registry moves past one, so a change of
definition is reviewed here rather than mixed in silently.
"""

_STAR_METRIC_PREFIX = "frame.star_"
"""The start of the names of the star width and shape metrics, whose rows of
the earlier definition are read too, under a name of their own."""


def earlier_star_key(metric: str) -> str:
    """Name the earlier definition's number of a star metric.

    Parameters
    ----------
    metric : `str`
        The metric's name.

    Returns
    -------
    key : `str`
        The key of the number in what `read_frame_measurements` gives. The
        two versions never share a key, so they are never mixed by accident.
    """
    return f"{metric}@{EARLIER_STAR_DEFINITION}"


_CALIBRATION_FOLDER_NAMES = frozenset({"dark", "bias", "flat"})
"""Folder names Ekos gives calibration exposures."""

_LIGHT_FOLDER_NAME = "light"
"""The folder name Ekos gives light exposures."""

_PROCESSED_FILE_MARKER = "processed"
"""Text in a file name that marks the output of post-processing.

A stacked image saved beside the raw frames (for example
``NGC_2403_Processed.fits``, 13,740 seconds long) is not a capture. The
science library's frame scan now skips such files. This check stays as a
second line of defence, because one recorded as a light frame would add hours
of exposure to a night that never had them.
"""


def normalize_name(name: str | None) -> str:
    """Reduce a device name to lowercase letters and digits.

    Returns
    -------
    normalized : `str`
        The normalized name, or an empty string for no name.
    """
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def equipment_spellings(astrometrics: Any, camera_name: str) -> set[str]:
    """List every normalized spelling of a camera's name.

    Parameters
    ----------
    astrometrics : `Any`
        The science library's high-level interface (``Astrometrics``); it
        holds the camera profiles.
    camera_name : `str`
        The camera's name, written in any spelling.

    Returns
    -------
    spellings : `set` [`str`]
        The name itself, the profile's name, its record name and its
        aliases, each normalized.
    """
    profile = profile_for_name(astrometrics, camera_name)
    return {
        normalize_name(name)
        for name in (camera_name, profile.camera_name, profile.record_name, *profile.name_aliases)
        if name
    }


def _positive(value: float | None) -> float | None:
    """Return `value` if it is a positive number, otherwise `None`.

    Returns
    -------
    value : `float` or `None`
        A zero or negative measurement is a failed fit, not a measurement.
    """
    return value if value is not None and value > 0 else None


StoredValue = tuple[float, int | None]
"""A stored number and the id of the row it came from."""


def merge_frame_row(
    values: dict[str, Any], row: Any, pinned: Mapping[str, int], usable: Callable[[Any], bool]
) -> None:
    """Add one newest stored row to the numbers, if it can be used.

    The capture history and the star-shape review both read the newest rows
    of each frame and metric (``latest_only``), so they keep the same rule.
    Only whole-frame rows (no color channel) of the pinned metrics count.
    The newest row gives the number when it is usable and at the pinned
    definition version; otherwise the frame has no number for that metric,
    because an unusable newest row hides an older usable one. A star metric's
    row of the earlier definition gives a number under `earlier_star_key`.

    Parameters
    ----------
    values : `dict`
        The numbers by subject and metric: the value and row id of each.
    row : `Any`
        A newest stored row (`QualityMeasurement`).
    pinned : `~collections.abc.Mapping` [`str`, `int`]
        The metrics that count, each with its pinned definition version.
    usable : `~collections.abc.Callable`
        Says whether a row holds a number that can be used (it has a value
        and is not marked not measured, and any other rule of the caller).
    """
    version = pinned.get(row.metric)
    if version is None or row.subject.level != SubjectLevel.FRAME or row.subject.channel is not None:
        return
    if not usable(row):
        return
    if row.definition_version == version:
        key = row.metric
    elif row.metric.startswith(_STAR_METRIC_PREFIX) and row.definition_version == version - 1:
        key = earlier_star_key(row.metric)
    else:
        return
    values.setdefault(row.subject.subject_id, {})[key] = (float(row.value), row.row_id)


def _has_value(row: Any) -> bool:
    """Say whether a stored frame row holds a number the capture history uses.

    Returns
    -------
    usable : `bool`
        True for a row that has a value and is not marked not measured.
    """
    return row.status != MeasurementStatus.NOT_MEASURED and row.value is not None


def read_frame_measurements(
    astrometrics: Any, metrics: Mapping[str, int] | None = None, target_id: str | None = None
) -> dict[str, dict[str, StoredValue]]:
    """Read the stored frame measurements the capture analysis uses.

    Only the newest row of each frame and metric is read, only for the
    pinned definition version, and only a row that holds a value. A frame
    measured per color plane has rows for each plane; those are left out
    here, since the star metrics used are those of the whole frame.

    Reading every frame of the library is one quality query for each
    metric. The science library keeps those reads and, on the next one,
    reads only the rows written since, so a repeat is quick. A caller that
    keeps the answer can ask whether it is still current with
    `frame_measurement_version`.

    Parameters
    ----------
    astrometrics : `Any`
        The science library's high-level interface (``Astrometrics``).
    metrics : `~collections.abc.Mapping` [`str`, `int`], optional
        The metrics to read, each with its pinned definition version.
        `PINNED_FRAME_METRICS` when omitted.
    target_id : `str`, optional
        Read only this target's frames. Every target's when omitted.

    Returns
    -------
    measurements : `dict`
        Keyed by frame key (see `Target._frame_subject_id`), then by metric:
        the `tuple` of each metric's value (`float`) and row id (`int` or
        `None`) of the stored measurement it came from.
    """
    pinned = PINNED_FRAME_METRICS if metrics is None else metrics
    values: dict[str, dict[str, StoredValue]] = {}
    for metric in pinned:
        for row in astrometrics.quality.records.query(
            metric=metric,
            level="frame",
            target=None if target_id is None else Target(id=target_id),
            latest_only=True,
        ):
            merge_frame_row(values, row, pinned, _has_value)
    return values


def frame_measurement_version(astrometrics: Any) -> tuple[str, ...]:
    """Give the data version of the stored frame measurements of the library.

    It is the science library's opaque data version of each pinned metric's
    frame rows (``quality.records.get_data_version``), a few short queries
    that read no rows. It changes whenever a frame row of one of those
    metrics is added or removed, so two equal versions mean
    `read_frame_measurements` gives the same numbers.

    Parameters
    ----------
    astrometrics : `Any`
        The science library's high-level interface (``Astrometrics``).

    Returns
    -------
    version : `tuple` [`str`, ...]
        One opaque text for each pinned metric, in name order.

    Notes
    -----
    A library that cannot be read raises the library's error.
    """
    records = astrometrics.quality.records
    return tuple(
        records.get_data_version(metric=metric, level="frame") for metric in sorted(PINNED_FRAME_METRICS)
    )


def telescope_names(astrometrics: Any) -> dict[str, str]:
    """Name the telescope of each stored observatory configuration.

    A frame names only its configuration (``configuration_id``), so this is
    how the telescope of a frame is found.

    Parameters
    ----------
    astrometrics : `Any`
        The science library's high-level interface (``Astrometrics``).

    Returns
    -------
    names : `dict` [`str`, `str`]
        The telescope's name, by configuration id.
    """
    return {
        configuration.id: configuration.telescope.name for configuration in astrometrics.equipment.query()
    }


def equipment_light_frames(
    astrometrics: Any, telescope_name: str, camera_name: str, targets: Sequence[Any] | None = None
) -> Iterator[tuple[Any, Any]]:
    """Walk the light frames taken with this telescope and camera.

    Parameters
    ----------
    astrometrics : `Any`
        The science library's high-level interface (``Astrometrics``).
    telescope_name : `str`
        Name of the imaging telescope.
    camera_name : `str`
        Name of the imaging camera, in any spelling its profile knows.
    targets : `Sequence` [`Target`], optional
        The library's targets, when the caller has just listed them.

    Yields
    ------
    target : `Target`
        The target the frame belongs to.
    frame : `FrameRecord`
        A light frame of the equipment that has a capture time. Output of
        post-processing recorded as a light frame is left out.
    """
    camera_spellings = equipment_spellings(astrometrics, camera_name)
    telescope_spelling = normalize_name(telescope_name)
    configuration_ids = {
        configuration_id
        for configuration_id, name in telescope_names(astrometrics).items()
        if normalize_name(name) == telescope_spelling
    }
    for target in astrometrics.targets.query().items if targets is None else targets:
        for frame in target.frames:
            if frame.capture.started_at is None:
                continue
            if _PROCESSED_FILE_MARKER in frame.path.rsplit("/", 1)[-1].lower():
                continue
            if normalize_name(frame.capture.camera or "") not in camera_spellings:
                continue
            if frame.configuration_id not in configuration_ids:
                continue
            yield target, frame


def star_values_of(values: Mapping[str, StoredValue]) -> tuple[float | None, float | None, int | None]:
    """Give a frame's star width and elongation, both of one definition.

    Parameters
    ----------
    values : `~collections.abc.Mapping`
        The frame's stored numbers (`read_frame_measurements`).

    Returns
    -------
    width_arcsec : `float` or `None`
        The star width, `None` when it is missing or not above zero.
    elongation : `float` or `None`
        The elongation.
    version : `int` or `None`
        The definition version of both, or `None` when the frame has neither.
    """
    for version, name in (
        (PRESENT_STAR_DEFINITION, str),
        (EARLIER_STAR_DEFINITION, earlier_star_key),
    ):
        width = values.get(name(STAR_WIDTH_METRIC))
        elongation = values.get(name(STAR_ELONGATION_METRIC))
        if width is not None or elongation is not None:
            return (
                None if width is None else _positive(width[0]),
                None if elongation is None else elongation[0],
                version,
            )
    return None, None, None


def frames_of_definition(frames: Iterable[CaptureFrame], version: int) -> list[CaptureFrame]:
    """Drop the star numbers of the frames measured in another way.

    Parameters
    ----------
    frames : `~collections.abc.Iterable` [`CaptureFrame`]
        The frames.
    version : `int`
        The definition version to keep.

    Returns
    -------
    frames : `list` [`CaptureFrame`]
        Every frame. One of another version has no star width and roundness.
    """
    return [
        frame
        if frame.star_definition_version in (None, version)
        else frame.model_copy(update={"star_width_arcsec": None, "roundness": None})
        for frame in frames
    ]


def history_star_definition(
    frames: Iterable[CaptureFrame], minimum_exposure_s: float | None, before_night: str | None = None
) -> int:
    """Choose the definition version an equipment's star history is read in.

    Parameters
    ----------
    frames : `~collections.abc.Iterable` [`CaptureFrame`]
        Every light frame of the equipment.
    minimum_exposure_s : `float` or `None`
        Shortest exposure whose star measurements count.
    before_night : `str` or `None`, optional
        Look only at nights earlier than this one.

    Returns
    -------
    version : `int`
        The newest version with as many nights as a baseline limit needs,
        else the one with the most nights.
    """
    counts: Counter[tuple[int | None, str]] = Counter(
        (frame.star_definition_version, night_of(frame))
        for frame in usable_star_frames(frames, minimum_exposure_s or 0.0)
    )
    minimum_frames = resolve_parameter(MINIMUM_FRAMES_PER_NIGHT).value
    nights = Counter(
        version
        for (version, night), count in counts.items()
        if version is not None and count >= minimum_frames and (before_night is None or night < before_night)
    )
    return definition_with_enough(nights, int(resolve_parameter(MINIMUM_BASELINE_SESSIONS).value))


def collect_capture_frames(
    astrometrics: Any,
    telescope_name: str,
    camera_name: str,
    targets: Sequence[Any] | None = None,
    stored: Mapping[str, Mapping[str, StoredValue]] | None = None,
) -> list[CaptureFrame]:
    """Read every light frame taken with this telescope and camera.

    Parameters
    ----------
    astrometrics : `Any`
        The science library's high-level interface (``Astrometrics``).
    telescope_name : `str`
        Name of the imaging telescope.
    camera_name : `str`
        Name of the imaging camera, in any spelling its profile knows.
    targets : `Sequence` [`Target`], optional
        The library's targets, when the caller has just listed them.
    stored : `~collections.abc.Mapping`, optional
        The frames' stored measurements, as `read_frame_measurements` gives
        them, when the caller keeps them. Read here when omitted.

    Returns
    -------
    frames : `list` [`CaptureFrame`]
        The equipment's light frames that have a capture time, oldest first.
        A frame with no capture time cannot be placed in a night and is left
        out, as is the output of post-processing recorded as a light frame.
        A measurement the frame lacks (or has only at another definition
        version) stays `None`.
    """
    if stored is None:
        stored = read_frame_measurements(astrometrics)
    frames = []
    for target, frame in equipment_light_frames(astrometrics, telescope_name, camera_name, targets):
        values = stored.get(target._frame_subject_id(frame), {})
        width, elongation, star_definition = star_values_of(values)
        pixel_scale = _positive(frame.capture.pixel_scale_arcsec)
        frames.append(
            CaptureFrame(
                path=frame.path,
                target_id=target.id,
                timestamp=frame.capture.started_at.timestamp(),
                exposure_s=float(frame.capture.exposure_s or 0.0),
                filter_name=str(frame.capture.filter.value),
                is_spectral=frame.is_spectral,
                sensor_temperature_c=frame.capture.sensor_temperature_c,
                saturated_pixel_fraction=values.get(SATURATED_FRACTION_METRIC, (None, None))[0],
                background_adu=values.get(BACKGROUND_METRIC, (None, None))[0],
                star_width_arcsec=width,
                # The elongation is long axis over short axis (at least 1),
                # and roundness is its inverse (at most 1).
                roundness=1.0 / elongation if elongation is not None and elongation >= 1.0 else None,
                star_definition_version=star_definition,
                altitude_deg=frame.pointing.altitude_deg,
                azimuth_deg=frame.pointing.azimuth_deg,
                pier_side=frame.pointing.pier_side,
                pixel_scale_arcsec=pixel_scale,
                binning=frame.capture.binning or 1,
                measurement_rows={
                    metric.split("@", 1)[0]: row_id
                    for metric, (_, row_id) in values.items()
                    if row_id is not None
                },
            )
        )
    frames.sort(key=lambda frame: frame.timestamp)
    return frames


def night_of(frame: CaptureFrame) -> str:
    """Name the observing night a frame was taken on.

    Returns
    -------
    night : `str`
        The local date on which the night began, for example ``"2026-09-24"``.
    """
    return observing_night_id(frame.timestamp)


def frames_by_night(frames: Iterable[CaptureFrame]) -> dict[str, list[CaptureFrame]]:
    """Group frames by the observing night they were taken on.

    Returns
    -------
    grouped : `dict` [`str`, `list` [`CaptureFrame`]]
        Each night's frames, in time order.
    """
    grouped: dict[str, list[CaptureFrame]] = defaultdict(list)
    for frame in frames:
        grouped[night_of(frame)].append(frame)
    return dict(grouped)


def usable_star_frames(frames: Iterable[CaptureFrame], minimum_exposure_s: float) -> list[CaptureFrame]:
    """Pick the frames whose star measurements say something about the sky.

    Spectroscopy frames are left out, since a dispersed star has no
    meaningful width. So are frames shorter than `minimum_exposure_s`:
    in a short exposure guiding error has no time to widen the star, and the
    bright single stars usually shot that briefly are clipped, which
    inflates their measured width.

    Returns
    -------
    usable : `list` [`CaptureFrame`]
        Imaging frames with a measured star width that are long enough.
    """
    return [
        frame
        for frame in frames
        if not frame.is_spectral
        and frame.star_width_arcsec is not None
        and frame.exposure_s >= minimum_exposure_s
    ]


MINIMUM_FRAMES_PER_EXPOSURE_LENGTH = TunedParameter(
    name="wayfinding.minimum_frames_per_exposure_length",
    default=10,
    unit="frames",
    description="Fewest frames an exposure length needs to count as one in use.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="WAY-D125",
)
"""Fewest frames an exposure length needs to count as one in use.

An exposure length tried a few times while testing is not a length the
equipment is used with.
"""

MAXIMUM_EXPOSURE_LENGTHS = TunedParameter(
    name="wayfinding.maximum_exposure_lengths",
    default=6,
    unit="exposure lengths",
    description="Most exposure lengths the exposure-length view reports, most used first.",
    role=ParameterRole.RECOMMENDATION,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="WAY-D125",
)
"""Most exposure lengths the exposure-length view reports, most used first."""


def frequent_exposure_lengths(frames: Iterable[CaptureFrame | NightFrame]) -> dict[float, int]:
    """Count the frames of each exposure length that is used often.

    Parameters
    ----------
    frames : `Iterable` [`CaptureFrame` or `NightFrame`]
        The equipment's light frames.

    Returns
    -------
    counts : `dict` [`float`, `int`]
        The number of frames, by exposure length in seconds, for the lengths
        with at least `MINIMUM_FRAMES_PER_EXPOSURE_LENGTH` frames.
    """
    counts: dict[float, int] = defaultdict(int)
    for frame in frames:
        counts[round(frame.exposure_s, 3)] += 1
    minimum = resolve_parameter(MINIMUM_FRAMES_PER_EXPOSURE_LENGTH).value
    return {length: count for length, count in counts.items() if count >= minimum}


def exposure_lengths_in_use(frames: Iterable[CaptureFrame], minimum_exposure_s: float) -> list[float]:
    """List the exposure lengths the equipment is actually used with.

    Only lengths long enough for guiding error to matter count, since guiding
    cannot spoil a shorter exposure.

    Parameters
    ----------
    frames : `Iterable` [`CaptureFrame`]
        The equipment's light frames.
    minimum_exposure_s : `float`
        Shortest exposure length that counts.

    Returns
    -------
    lengths : `list` [`float`]
        Lengths with at least `MINIMUM_FRAMES_PER_EXPOSURE_LENGTH` frames, the
        `MAXIMUM_EXPOSURE_LENGTHS` most used if there are more, shortest first.
    """
    used = [
        (length, count)
        for length, count in frequent_exposure_lengths(
            frame for frame in frames if frame.exposure_s >= minimum_exposure_s
        ).items()
    ]
    used.sort(key=lambda item: -item[1])
    return sorted(length for length, _ in used[: resolve_parameter(MAXIMUM_EXPOSURE_LENGTHS).value])


def capture_kind(capture: EkosCapture) -> str:
    """Tell what kind of exposure an Ekos capture was.

    Ekos saves each kind in its own folder (``.../Light/...``, ``.../Dark/``),
    so the saved path names the kind. A capture with no saved path (older
    Ekos versions did not log it) has an unknown kind.

    Returns
    -------
    kind : `str`
        ``"calibration"`` for a dark, bias or flat, ``"light"`` for a light,
        or ``"unknown"`` if the path says neither.
    """
    folders = {part.lower() for part in capture.file_path.split("/") if part}
    if folders & _CALIBRATION_FOLDER_NAMES:
        return "calibration"
    if _LIGHT_FOLDER_NAME in folders:
        return "light"
    return "unknown"


def night_captures(contexts: Iterable[EkosSessionContext], night: str) -> tuple[list[EkosCapture], int, bool]:
    """Collect one night's captures and aborts from the Ekos records.

    Parameters
    ----------
    contexts : `Iterable` [`EkosSessionContext`]
        Every recorded Ekos session.
    night : `str`
        The observing night.

    Returns
    -------
    captures : `list` [`EkosCapture`]
        Every exposure Ekos finished that night.
    aborted : `int`
        How many exposures it cancelled.
    has_record : `bool`
        Whether any session record exists for the night.
    """
    captures: list[EkosCapture] = []
    aborted = 0
    has_record = False
    for context in contexts:
        if context.session_id != night:
            continue
        has_record = True
        captures.extend(context.captures)
        aborted += len(context.aborted_captures)
    return captures, aborted, has_record


def collect_capture_baseline_values(
    frames: Sequence[CaptureFrame],
    contexts: Iterable[EkosSessionContext],
    minimum_exposure_s: float | None,
    before_night: str | None = None,
) -> dict[str, list[float]]:
    """Summarise each earlier night of this equipment's captures.

    Only nights with frames from this equipment count, so a change of
    equipment starts with an empty history. For each such night this gives
    the median star width and roundness of the imaging frames, and the share
    of exposures Ekos cancelled.

    Parameters
    ----------
    frames : `Sequence` [`CaptureFrame`]
        Every light frame of the equipment in use.
    contexts : `Iterable` [`EkosSessionContext`]
        Every recorded Ekos session.
    minimum_exposure_s : `float` or `None`
        Shortest exposure whose star measurements count. `None` when it is
        not yet known, in which case no star-quality history is built.
    before_night : `str` or `None`, optional
        If given, only nights earlier than this one are read. Judging a night
        against a history that includes that night, or later ones, would let
        a bad night make itself look normal.

    Returns
    -------
    baseline_values : `dict` [`str`, `list` [`float`]]
        ``"night_star_width"`` (arcseconds), ``"night_star_roundness"`` and
        ``"capture_abort_fraction"``, one value per qualifying night.
    """
    contexts = list(contexts)
    widths: list[float] = []
    roundnesses: list[float] = []
    abort_fractions: list[float] = []
    for night, night_frames in sorted(frames_by_night(frames).items()):
        if before_night is not None and night >= before_night:
            continue
        if len(night_frames) < resolve_parameter(MINIMUM_FRAMES_PER_NIGHT).value:
            continue
        if minimum_exposure_s is not None:
            measured = usable_star_frames(night_frames, minimum_exposure_s)
            if len(measured) >= resolve_parameter(MINIMUM_FRAMES_PER_NIGHT).value:
                widths.append(statistics.median(frame.star_width_arcsec for frame in measured))
                night_roundness = [frame.roundness for frame in measured if frame.roundness is not None]
                if len(night_roundness) >= resolve_parameter(MINIMUM_FRAMES_PER_NIGHT).value:
                    roundnesses.append(statistics.median(night_roundness))
        captures, aborted, has_record = night_captures(contexts, night)
        attempts = len(captures) + aborted
        if has_record and attempts >= resolve_parameter(MINIMUM_ATTEMPTS_PER_NIGHT).value:
            abort_fractions.append(aborted / attempts)
    return {
        "night_star_width": widths,
        "night_star_roundness": roundnesses,
        "capture_abort_fraction": abort_fractions,
    }


def roundness_baseline_signature(
    frames: Iterable[Any],
    stored: Mapping[str, Mapping[str, StoredValue]],
    before_night: str | None = None,
) -> tuple[Any, ...]:
    """Describe every frame that can change a night's median roundness.

    `collect_capture_baseline_values` adds a night's median roundness only
    when the night has at least ``MINIMUM_FRAMES_PER_NIGHT`` frames that are
    not spectral, have a positive star width, have a roundness (an
    elongation of at least 1) and are long enough. A frame that lacks any of
    the first three cannot be one of them, whatever its exposure time, and a
    night with fewer such frames than the minimum adds nothing. So this
    lists only the frames that have all three, of the nights with enough of
    them: each frame's night, subject, exposure time, elongation and the
    definition version of its star numbers. When
    this signature is the same, the roundness series is the same for every
    shortest exposure time (which comes from the guiding records).

    A frame that was just indexed and not yet measured, a frame whose width
    or elongation is missing or unusable, and a spectral frame leave the
    signature as it is. A frame that gains both rows, changes its exposure
    time, spectral flag or night, or is removed or set aside (it leaves the
    target's frame list) changes it.

    Parameters
    ----------
    frames : `~collections.abc.Iterable`
        The equipment's light frames, each with ``night``, ``subject_id``,
        ``exposure_s`` and ``is_spectral`` (a ``NightFrame``). They must be
        the frames `collect_capture_frames` reads.
    stored : `~collections.abc.Mapping`
        The frames' stored measurements (`read_frame_measurements`).
    before_night : `str` or `None`, optional
        Leave out this night and later ones, as
        `collect_capture_baseline_values` does.

    Returns
    -------
    signature : `tuple`
        The minimum frame count, then, for each night with enough frames,
        the night and its sorted frames.
    """
    minimum = resolve_parameter(MINIMUM_FRAMES_PER_NIGHT).value
    by_night: dict[str, list[tuple[str, float, float, int | None]]] = defaultdict(list)
    for frame in frames:
        if frame.is_spectral or (before_night is not None and frame.night >= before_night):
            continue
        values = stored.get(frame.subject_id, {})
        width, elongation, version = star_values_of(values)
        if width is None or elongation is None or elongation < 1.0:
            continue
        by_night[frame.night].append((frame.subject_id, float(frame.exposure_s), elongation, version))
    return (
        minimum,
        tuple(
            (night, tuple(sorted(night_frames)))
            for night, night_frames in sorted(by_night.items())
            if len(night_frames) >= minimum
        ),
    )
