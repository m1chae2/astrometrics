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

The frame record supplies when and how a frame was taken. Only the star width
is read from the stored measurements (`read_star_widths`), because they say in
which of the two ways it was measured (`star_definitions`).
"""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from astrometricslib.arguments import observing_night_id
from astrometricslib.parameters import (
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
    resolve_parameter,
)
from wayfindinglib.analytics.camera_profiles import profile_for_name
from wayfindinglib.analytics.performance_envelope import (
    MINIMUM_ATTEMPTS_PER_NIGHT,
    MINIMUM_BASELINE_SESSIONS,
    MINIMUM_FRAMES_PER_NIGHT,
)
from wayfindinglib.analytics.star_definitions import (
    STAR_DEFINITIONS,
    STAR_WIDTH_ARCSEC_METRIC,
    definition_with_enough,
)
from wayfindinglib.models.session.capture_frame import CaptureFrame
from wayfindinglib.models.session.ekos_session import EkosCapture, EkosSessionContext

if TYPE_CHECKING:
    from wayfindinglib.analytics.night_index import NightFrame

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


def read_star_widths(
    astrometrics: Any, metric: str = STAR_WIDTH_ARCSEC_METRIC
) -> dict[str, tuple[float, int]]:
    """Read the stored star width of every frame of the library.

    Parameters
    ----------
    astrometrics : `Any`
        The science library's high-level interface (``Astrometrics``).
    metric : `str`, optional
        The width in arcseconds or in pixels (see `star_definitions`).

    Returns
    -------
    widths : `dict` [`str`, `tuple` [`float`, `int`]]
        For each frame id, the newest width and the definition version it was
        measured in. Widths of two versions must not be compared. A frame
        with no width above zero is left out.
    """
    return {
        row.subject.subject_id: (row.value, row.definition_version)
        for row in astrometrics.quality.records.query(metric=metric, level="frame")
        if row.value is not None and row.value > 0.0 and row.definition_version in STAR_DEFINITIONS
    }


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


def frames_of_definition(frames: Iterable[CaptureFrame], version: int) -> list[CaptureFrame]:
    """Drop the star width of the frames measured in another way.

    Parameters
    ----------
    frames : `~collections.abc.Iterable` [`CaptureFrame`]
        The frames.
    version : `int`
        The definition version to keep.

    Returns
    -------
    frames : `list` [`CaptureFrame`]
        Every frame. One of another version has no star width.
    """
    return [
        frame
        if frame.star_definition_version in (None, version)
        else frame.model_copy(update={"star_width_arcsec": None})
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
    star_widths: Mapping[str, tuple[float, int]] | None = None,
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
    star_widths : `~collections.abc.Mapping`, optional
        The star widths, as `read_star_widths` gives them, when the caller
        keeps them. Read here when omitted.

    Returns
    -------
    frames : `list` [`CaptureFrame`]
        The equipment's light frames that have a capture time, oldest first.
        A frame with no capture time cannot be placed in a night and is left
        out, as is the output of post-processing recorded as a light frame.
    """
    if star_widths is None:
        star_widths = read_star_widths(astrometrics)
    frames = []
    for target, frame in equipment_light_frames(astrometrics, telescope_name, camera_name, targets):
        width, star_definition = star_widths.get(target._frame_subject_id(frame), (None, None))
        frames.append(
            CaptureFrame(
                path=frame.path,
                target_id=target.id,
                timestamp=frame.capture.started_at.timestamp(),
                exposure_s=float(frame.capture.exposure_s or 0.0),
                is_spectral=frame.is_spectral,
                sensor_temperature_c=frame.capture.sensor_temperature_c,
                star_width_arcsec=width,
                star_definition_version=star_definition,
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
    before_night: str | None = None,
) -> dict[str, list[float]]:
    """Summarise each earlier night of this equipment's captures.

    Only nights with frames from this equipment count, so a change of
    equipment starts with an empty history. For each such night this gives
    the share of exposures Ekos cancelled.

    Parameters
    ----------
    frames : `Sequence` [`CaptureFrame`]
        Every light frame of the equipment in use.
    contexts : `Iterable` [`EkosSessionContext`]
        Every recorded Ekos session.
    before_night : `str` or `None`, optional
        If given, only nights earlier than this one are read. Judging a night
        against a history that includes that night, or later ones, would let
        a bad night make itself look normal.

    Returns
    -------
    baseline_values : `dict` [`str`, `list` [`float`]]
        ``"capture_abort_fraction"``, one value per qualifying night.
    """
    contexts = list(contexts)
    abort_fractions: list[float] = []
    for night, night_frames in sorted(frames_by_night(frames).items()):
        if before_night is not None and night >= before_night:
            continue
        if len(night_frames) < resolve_parameter(MINIMUM_FRAMES_PER_NIGHT).value:
            continue
        captures, aborted, has_record = night_captures(contexts, night)
        attempts = len(captures) + aborted
        if has_record and attempts >= resolve_parameter(MINIMUM_ATTEMPTS_PER_NIGHT).value:
            abort_fractions.append(aborted / attempts)
    return {"capture_abort_fraction": abort_fractions}
