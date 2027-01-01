"""Purpose: Add to the plan what only the apps need to show it.

Description: Both apps show one chip for each observation, such as "Skipped",
"Interrupts M 31" or "No darks". The backend decides here which one it is, its
words and its color, so the apps show the same. The library says why the
night left an observation behind in one of a few fixed words, its ``reason``.

The two classes add the chip to the library's records in what the backend
sends. They keep the library's names, so the TypeScript types keep them too.
"""

import math
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from astrometricslib import FilterType
from wayfindinglib import Observation as LibraryObservation
from wayfindinglib import ObservationSchedule as LibrarySchedule

__all__ = [
    "PROBLEM_CODES",
    "Observation",
    "ObservationChip",
    "ObservationSchedule",
    "add_chips",
    "end_by",
    "label_observation",
    "label_schedule",
    "night_start",
    "stretch_end",
]

type ChipTone = Literal["error", "warning", "info", "ok", "neutral"]
"""How a chip looks. The apps give each its color, such as red for an error."""

type ChipCode = Literal[
    "suggested",
    "running",
    "complete",
    "incomplete",
    "waiting_for_download",
    "skipped",
    "alignment_failed",
    "focus_failed",
    "guiding_failed",
    "failed",
    "left_out",
    "no_filter",
    "too_low",
    "no_position",
    "before_dark",
    "after_dawn",
    "interrupts",
    "interrupted",
    "not_up",
    "sets",
    "late",
    "no_exposures",
    "calibration_missing",
]
"""What a chip says, for a program."""

PROBLEM_CODES = frozenset({
    "before_dark",
    "after_dawn",
    "interrupts",
    "interrupted",
    "not_up",
    "sets",
    "late",
})
"""The chips about a place in the night, which follow the clock."""

_LEFT_OUT_CODES: dict[str, ChipCode] = {
    "Skipped": "skipped",
    "Alignment failure": "alignment_failed",
    "Focus failure": "focus_failed",
    "Guiding failure": "guiding_failed",
    "Failed": "failed",
    "Left out": "left_out",
    "No filter": "no_filter",
    "Too low": "too_low",
    "No position": "no_position",
}
"""The library's words for a target the night left behind, and their codes."""

_FILTER_NAMES = {"Luminance": "L", "Red": "R", "Green": "G", "Blue": "B", "Star Analyzer 200": "SPEC"}
"""The short names the apps show for the library's filter names."""


class ObservationChip(BaseModel):
    """The one thing to say about an observation."""

    code: ChipCode = Field(description="What it says, for a program.")
    label: str = Field(description='The words to show, such as "Too low".')
    tone: ChipTone = Field(description="How it looks.")
    at_utc: datetime | None = Field(
        default=None, description="A time to show after the words, as local clock time. `None` for none."
    )


class DarkRow(BaseModel):
    """Calibration frames the session takes after all the targets."""

    frame_type: Literal["DARK", "FLAT", "BIAS"] = Field(default="DARK", description="The kind of frame.")
    filter: FilterType = Field(default=FilterType.NONE, description="A flat's filter; none for the others.")
    exposure_s: float | None = Field(
        description="The exposure of one frame, in seconds. `None` for a bias, and for a flat whose "
        "exposure is found automatically."
    )
    gain: int | None = None
    offset: int | None = None
    binning: int | None = None
    count: int = Field(description="Frames asked for: the largest count asked for this setting.")
    frames_taken: int = Field(description="Frames taken tonight.")


class Observation(LibraryObservation):
    """An observation as the apps read it."""

    # The library's sentence. The apps show the chip.
    reason: str = Field(default="", exclude=True)
    chip: ObservationChip | None = Field(
        default=None, description="The one thing to say about it. `None` when it only waits for its turn."
    )
    is_plan_fixed: bool = Field(
        default=False,
        description="Whether pictures were taken, so a changed plan would be another observation.",
    )
    light_frames: int = Field(default=0, description="Pictures of the sky planned.")
    light_frames_taken: int = Field(default=0, description="Those taken.")
    light_left_s: float = Field(default=0.0, description="Time the ones left take, in seconds.")
    expected: Any = Field(default=None, exclude=True)
    target_kinds: list[str] = Field(
        default_factory=list,
        description='"galaxy", "nebula", "cluster" or "star". Two for a cluster with a nebula.',
    )
    is_variable: bool = Field(
        default=False,
        description="The target is a known variable star, or a variable star was found in its field.",
    )
    has_emission_star: bool = Field(
        default=False,
        description=(
            "Your spectra found a star with emission lines in the target's field, or the target is such a "
            "star. A possible line counts; a glowing nebula does not."
        ),
    )
    frame_verdicts: dict[str, int] = Field(
        default_factory=dict,
        description=(
            "Of the observation being taken: how many of its pictures got each word of the live check, such "
            'as {"good": 12, "clouded": 3}. Empty for the others.'
        ),
    )
    expected_start_utc: datetime | None = Field(
        default=None,
        description="When it is expected to start. `None` outside tonight's schedule and when done.",
    )
    expected_end_utc: datetime | None = Field(default=None, description="When it is expected to end.")
    problem_kind: str | None = Field(
        default=None,
        description=(
            '``"before_dark"``, ``"after_dawn"``, ``"overlaps"``, ``"not_up"``, ``"sets"`` or ``"late"`` '
            "when the plan cannot be kept, else `None`."
        ),
    )
    problem_at_utc: datetime | None = Field(default=None, description="When that happens.")
    problem_target: str | None = Field(
        default=None, description='The one it interrupts, or that interrupts it, for ``"overlaps"``.'
    )
    wait_kind: str | None = Field(
        default=None,
        description='``"start_time"``, ``"altitude"`` or ``"darkness"`` when the telescope waits for it.',
    )
    wait_until_utc: datetime | None = Field(default=None, description="When that wait ends.")
    gap_before_min: int | None = Field(
        default=None,
        description=(
            "Minutes the telescope stands still before it, after the observation before it, or after full "
            "darkness for the first one. `None` when under five."
        ),
    )
    moon_distance_deg: float | None = Field(
        default=None,
        description=(
            "Degrees between the Moon and the target in the middle of its expected time or, without one, "
            "of the time it is high enough in full darkness. `None` outside tonight's schedule."
        ),
    )
    moon_is_close: bool = Field(
        default=False,
        description=(
            "Whether moonlight is likely to spoil it: the Moon within 30 degrees, more than half lit and up "
            "during its expected pictures or, without them, while it is high enough in full darkness."
        ),
    )


class NightEvent(BaseModel):
    """One thing the night holds, in running order."""

    kind: Literal["setup", "target", "gap", "dark", "darks"]
    state: Literal["done", "running", "next"]
    start_utc: datetime | None = None
    end_utc: datetime | None = None
    duration_s: float = Field(default=0.0, description="How long it takes, in seconds.")
    observation_id: str | None = Field(default=None, description="Of a setup or a target.")
    step: str | None = Field(default=None, description="What a setup under way does, in words.")
    meridian_flip_utc: datetime | None = Field(
        default=None,
        description=(
            "Of a target: when the mount changes sides while its pictures are taken. `None` when it does "
            "not. The times do not allow for how long that takes."
        ),
    )


class NightMoon(BaseModel):
    """The Moon during the night that the plan shows."""

    illumination_percent: float = Field(description="The lit part of the Moon, from 0 to 100.")
    up_at_sunset: bool = Field(
        default=False,
        description="Whether it is up at sunset. With no rise or set, it says if it is up all night.",
    )
    rise_utc: datetime | None = Field(
        default=None, description="When it rises between sunset and sunrise. `None` if it does not."
    )
    set_utc: datetime | None = Field(
        default=None, description="When it sets between sunset and sunrise. `None` if it does not."
    )


class ObservationSchedule(LibrarySchedule):
    """A night's schedule as the apps read it."""

    observations: list[Observation] = Field(default_factory=list)
    # The library's names for these are not sent: the apps read the ones below.
    sunset_at: datetime | None = Field(default=None, exclude=True)
    dark_start_at: datetime | None = Field(default=None, exclude=True)
    dark_end_at: datetime | None = Field(default=None, exclude=True)
    sunrise_at: datetime | None = Field(default=None, exclude=True)
    events: list[Any] | None = Field(default=None, exclude=True)
    light_frames: int = Field(default=0, description="Pictures of the sky planned tonight.")
    light_frames_taken: int = Field(default=0, description="Those taken.")
    light_left_s: float = Field(default=0.0, description="Time the ones still to take need, in seconds.")
    night_starts_utc: datetime | None = Field(
        default=None,
        description=(
            "The Sun's noon at the telescope with which this night begins. A picture taken from then on "
            "is from this night, whatever zone a screen is in. `None` when the site is not known."
        ),
    )
    sunset_utc: datetime | None = Field(default=None, description="When the Sun sets before this night.")
    dark_starts_utc: datetime | None = Field(
        default=None, description="When it is fully dark (Sun 18 degrees down). `None` if it never is."
    )
    dark_ends_utc: datetime | None = Field(default=None, description="When full darkness ends.")
    sunrise_utc: datetime | None = Field(default=None, description="When the Sun rises after this night.")
    night_darks: list[DarkRow] = Field(
        default_factory=list,
        description="The night's own calibration frames and those of its observations, equal rows merged, "
        "in the order they are taken: flats, then darks, then biases.",
    )
    night_events: list[NightEvent] = Field(
        default_factory=list,
        description="The night in running order: before each target its gap and setup, the calibration "
        "frames last.",
    )
    moon: NightMoon | None = Field(
        default=None, description="The Moon this night. `None` when the site is not known."
    )


def night_start(schedule: LibrarySchedule) -> datetime | None:
    """Give the noon at the telescope with which a schedule's night begins.

    Parameters
    ----------
    schedule : `wayfindinglib.ObservationSchedule`
        The schedule, with the times of its night.

    Returns
    -------
    noon : `datetime` or `None`
        12 hours before the middle of the night, taken from sunset and
        sunrise, or else from the dark hours. `None` when neither pair is
        there, as with no site.
    """
    for start, end in (
        (schedule.sunset_at, schedule.sunrise_at),
        (schedule.dark_start_at, schedule.dark_end_at),
    ):
        if start is not None and end is not None:
            return (start + (end - start) / 2 - timedelta(hours=12)).replace(second=0, microsecond=0)
    return None


def _calibration_label(observation: LibraryObservation) -> str | None:
    """Say which calibration frames are missing, in a few words.

    Returns
    -------
    label : `str` or `None`
        Such as ``"No L flats"`` or ``"No darks/flats"``, or `None`.
    """
    rows = getattr(observation, "missing_calibration", [])
    darks = {row.exposure_s for row in rows if row.frame_type == "DARK"}
    flats = {str(getattr(row.filter, "value", row.filter)) for row in rows if row.frame_type == "FLAT"}
    if darks and flats:
        return "No darks/flats"
    if darks:
        return f"No {next(iter(darks)):g} s darks" if len(darks) == 1 else "No darks"
    if flats:
        if len(flats) > 1:
            return "No flats"
        name = next(iter(flats))
        return f"No {_FILTER_NAMES.get(name, name)} flats"
    return None


def _is_all_taken(observation: Any) -> bool:
    """Tell whether every planned picture was taken.

    Returns
    -------
    is_taken : `bool`
        Pictures that are still on the telescope count.
    """
    if not observation.plan.exposures:
        return False
    remaining = observation.remaining
    return remaining is None or (
        bool(remaining.exposures)
        and all(row.frames_taken >= row.frames_planned for row in remaining.exposures)
    )


def _interrupts(observation: Observation, others: Sequence[Observation]) -> bool:
    """Tell which of two that run into each other cuts the other off.

    Returns
    -------
    interrupts : `bool`
        True for the one with a set start. With a set start on both or on
        neither, true for the one that starts later.
    """

    def has_set_start(item: Observation) -> bool:
        """Tell whether the user gave it a start time.

        Returns
        -------
        has_start : `bool`
            True if so.
        """
        return item.plan.timing == "START_AT"

    named = [
        item for item in others if item.id != observation.id and item.target_id == observation.problem_target
    ]
    other = next((item for item in named if item.problem_kind == "overlaps"), named[0] if named else None)
    if other is None or has_set_start(observation) != has_set_start(other):
        return has_set_start(observation)
    if observation.expected_start_utc is None or other.expected_start_utc is None:
        return False
    return observation.expected_start_utc > other.expected_start_utc


def _problem_chip(observation: Observation, others: Sequence[Observation]) -> ObservationChip | None:
    """Say what is wrong with an observation's place in the night.

    Returns
    -------
    chip : `ObservationChip` or `None`
        Red for what spoils pictures or cuts another target off, else
        yellow. `None` when nothing is wrong.
    """
    at = observation.problem_at_utc
    match observation.problem_kind:
        case "overlaps":
            name = observation.problem_target or "another target"
            if _interrupts(observation, others):
                return ObservationChip(code="interrupts", label=f"Interrupts {name}", tone="error")
            return ObservationChip(code="interrupted", label=f"Interrupted by {name}", tone="error")
        case "before_dark":
            return ObservationChip(code="before_dark", label="Before dark", tone="error")
        case "after_dawn":
            return ObservationChip(code="after_dawn", label="After dawn", tone="error")
        case "not_up":
            return ObservationChip(code="not_up", label="Not up yet", tone="warning")
        case "late" if at is not None:
            return ObservationChip(code="late", label="Ends", tone="warning", at_utc=at)
        case "sets" if at is not None:
            return ObservationChip(code="sets", label="Sets at", tone="warning", at_utc=at)
    return None


def _chip(observation: Observation, others: Sequence[Observation]) -> ObservationChip | None:
    """Pick the most important thing to say about an observation.

    Returns
    -------
    chip : `ObservationChip` or `None`
        First why it was left behind, then that it is being taken, then what
        is wrong with its place in the night, then what it lacks. `None` for
        one that only waits for its turn.
    """
    match observation.status:
        case "incomplete":
            code = _LEFT_OUT_CODES.get(observation.reason)
            if code is None:
                return ObservationChip(code="incomplete", label="Incomplete", tone="warning")
            # A skip was the user's own choice.
            tone: ChipTone = "neutral" if code == "skipped" else "warning"
            return ObservationChip(code=code, label=observation.reason, tone=tone)
        case "running":
            return ObservationChip(code="running", label="Running", tone="info")
        case "complete":
            return ObservationChip(code="complete", label="Done", tone="ok")
        case "suggested":
            return ObservationChip(code="suggested", label="Suggested", tone="info")
    if _is_all_taken(observation):
        return ObservationChip(code="waiting_for_download", label="Not downloaded", tone="info")
    problem = _problem_chip(observation, others)
    if problem is not None and problem.tone == "error":
        return problem
    if not observation.plan.exposures:
        return ObservationChip(code="no_exposures", label="No exposures", tone="warning")
    if problem is not None:
        return problem
    missing = _calibration_label(observation)
    return (
        None
        if missing is None
        else ObservationChip(code="calibration_missing", label=missing, tone="warning")
    )


def add_chips(observations: Sequence[Observation]) -> None:
    """Give each observation its chip.

    Parameters
    ----------
    observations : `~collections.abc.Sequence` [`Observation`]
        The observations of one night, with their expected times. Each is
        changed.
    """
    for observation in observations:
        observation.chip = _chip(observation, observations)


def line_key(row: Any) -> tuple[str, str, float | None]:
    """Give what tells one line of the night's calibration from another.

    Parameters
    ----------
    row : `DarkRow` or `wayfindinglib.ExposureRequest`
        A calibration row.

    Returns
    -------
    key : `tuple`
        Its frame type, a flat's filter and a dark's exposure. A flat's
        exposure and a bias's say nothing: they are found or set for you.
    """
    kind = str(getattr(row, "frame_type", "DARK"))
    named = getattr(row, "filter", FilterType.NONE)
    filter_name = str(getattr(named, "name", named)) if kind == "FLAT" else ""
    return kind, filter_name, row.exposure_s if kind == "DARK" else None


def _same_setting(first: DarkRow, second: Any) -> bool:
    """Say whether a row of the night's own calibration fits a line.

    Returns
    -------
    is_same : `bool`
        Whether the frame type, a flat's filter and a dark's exposure are
        equal, and gain, offset and binning agree where both rows name them.
        The session merges them by the same rule.
    """
    one, other = line_key(first), line_key(second)
    if one[:2] != other[:2]:
        return False
    if one[0] == "DARK" and not math.isclose(one[2], other[2]):
        return False
    return all(
        left is None or right is None or left == right
        for left, right in (
            (first.gain, second.gain),
            (first.offset, second.offset),
            (first.binning, second.binning),
        )
    )


def _line(row: Any, count: int, frames_taken: int) -> DarkRow:
    """Make one line of the night's calibration from a plan row.

    Returns
    -------
    line : `DarkRow`
        With the row's settings.
    """
    kind = str(row.frame_type)
    return DarkRow(
        frame_type=kind,
        filter=row.filter if kind == "FLAT" else FilterType.NONE,
        exposure_s=None if kind == "BIAS" else row.exposure_s,
        gain=row.gain,
        offset=row.offset,
        binning=row.binning,
        count=count,
        frames_taken=frames_taken,
    )


_LINE_ORDER = ("FLAT", "DARK", "BIAS")
"""The order the session takes the kinds in."""


def _night_darks(
    observations: list[LibraryObservation], own_darks: Sequence[tuple[Any, int]] = ()
) -> list[DarkRow]:
    """Merge the calibration rows of a night, as the session takes them.

    Parameters
    ----------
    observations : `list` [`wayfindinglib.Observation`]
        The night's observations, for their calibration rows.
    own_darks : `~collections.abc.Sequence` [`tuple`], optional
        The night's own calibration rows, each with the frames taken of it.

    Returns
    -------
    rows : `list` [`DarkRow`]
        One for each kind, filter, dark exposure, gain, offset and binning,
        with the largest count asked for; flats first, then darks and biases.
    """
    rows: list[DarkRow] = []

    def add(row: Any, taken: int) -> None:
        """Count one plan row in, once with the lines equal to it."""
        have = min(taken, row.count)
        found = next((item for item in rows if _same_setting(item, row)), None)
        if found is None:
            rows.append(_line(row, row.count, have))
            return
        found.count = max(found.count, row.count)
        found.frames_taken = max(found.frames_taken, have)
        for name in ("gain", "offset", "binning"):
            if getattr(found, name) is None:
                setattr(found, name, getattr(row, name))

    for observation in observations:
        plan = getattr(observation, "plan", None)
        remaining = getattr(observation, "remaining", None)
        for index, row in enumerate(getattr(plan, "exposures", [])):
            if getattr(row, "frame_type", None) in (None, "LIGHT"):
                continue
            left = remaining.exposures[index] if remaining is not None else None
            # With nothing left to take, every frame of the row is there.
            add(row, left.frames_taken if left is not None else row.count)
    for row, taken in own_darks:
        add(row, taken)
    return sorted(
        rows,
        key=lambda row: (_LINE_ORDER.index(row.frame_type), str(row.filter.name), row.exposure_s or 0.0),
    )


def stretch_end(events: Sequence[Any]) -> datetime | None:
    """Give when what is under way ends, with all that follows without a wait.

    A wait ends at a set time, so what comes after it ends no sooner when what
    is before it does.

    Parameters
    ----------
    events : `~collections.abc.Sequence`
        The night's events in running order (`NightEvent`).

    Returns
    -------
    end : `datetime` or `None`
        The latest end before the next wait, of what is not over. The free
        dark is no work. `None` when nothing has an end.
    """
    ends = []
    for event in events:
        if event.kind == "gap" and event.state == "next":
            break
        if event.kind != "dark" and event.state != "done" and event.end_utc is not None:
            ends.append(event.end_utc)
    return max(ends, default=None)


def end_by(schedule: ObservationSchedule, end: datetime, most_s: float) -> ObservationSchedule:
    """Give a schedule in which what is under way ends at a given moment.

    The counts take a picture as not taken until it is saved, so the times hold
    the whole of the one under way. Everything that follows it without a wait
    moves by the same amount, and a wait then lasts longer.

    Parameters
    ----------
    schedule : `ObservationSchedule`
        Tonight's schedule as read. It is not changed.
    end : `datetime`
        When `stretch_end` of it should be, as the session has it.
    most_s : `float`
        The largest move that one picture explains. A larger one is not made.

    Returns
    -------
    schedule : `ObservationSchedule`
        A copy with moved times, or the one given.
    """
    found = stretch_end(schedule.night_events)
    if found is None or not 0 < abs((found - end).total_seconds()) <= most_s:
        return schedule
    early = found - end
    events = [event.model_copy() for event in schedule.night_events]
    under_way = {event.observation_id for event in events if event.state == "running"}
    moved = set()
    for event in events:
        if event.state == "done":
            continue
        is_wait = event.kind == "gap" and event.state == "next"
        if event.state != "running" and event.start_utc is not None:
            event.start_utc -= early
        if is_wait or event.kind == "dark":
            # It still ends at its own time.
            event.duration_s += early.total_seconds()
        elif event.end_utc is not None:
            event.end_utc -= early
            moved.add(event.observation_id)
        if is_wait:
            break
    observations = [item.model_copy() for item in schedule.observations]
    for item in observations:
        if item.id not in moved:
            continue
        if item.expected_end_utc is not None:
            item.expected_end_utc -= early
        if item.id not in under_way and item.expected_start_utc is not None:
            item.expected_start_utc -= early
    return schedule.model_copy(update={"night_events": events, "observations": observations})


def label_observation(observation: LibraryObservation) -> Observation:
    """Give the apps' form of an observation.

    Parameters
    ----------
    observation : `wayfindinglib.Observation`
        The library's record.

    Returns
    -------
    observation : `Observation`
        The same values, with its chip.
    """
    made = Observation.model_construct(**dict(observation))
    made.is_plan_fixed = (
        observation.captured is not None or observation.status == "running" or _is_all_taken(observation)
    )
    add_chips([made])
    return made


def label_schedule(schedule: LibrarySchedule) -> ObservationSchedule:
    """Give the apps' form of a schedule and its observations.

    Parameters
    ----------
    schedule : `wayfindinglib.ObservationSchedule`
        The library's record.

    Returns
    -------
    schedule : `ObservationSchedule`
        The same values, with the observations in the apps' form.
    """
    values = dict(schedule)
    values["observations"] = [label_observation(item) for item in schedule.observations]
    # A schedule in a list has its own darks not yet counted.
    taken = schedule.calibration_taken or [0] * len(schedule.calibration)
    values["night_darks"] = _night_darks(
        schedule.observations, list(zip(schedule.calibration, taken, strict=True))
    )
    values["night_events"] = []
    # Given in the apps' words by the plan service.
    values["moon"] = None
    return ObservationSchedule.model_construct(**values)
