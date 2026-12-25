"""Purpose: Add to the plan what only the apps need to show it.

Description: An observation that the night left behind carries one short
label, such as "Alignment failure" or "Skipped", that both apps show as a
chip. The library says why in the observation's ``reason``, as one of a few
fixed sentences, and this module turns those into the label. The library keeps
the cause in no field of its own, so the sentences are what is read.

The two classes add the label to the library's records in what the backend
sends. They keep the library's names, so the TypeScript types keep them too.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from wayfindinglib import Observation as LibraryObservation
from wayfindinglib import ObservationPackage as LibraryPackage

__all__ = ["Observation", "ObservationPackage", "label_observation", "label_package"]

_SKIPPED = "Skipped by you"
"""How the library's reason starts after Next target."""

_LEFT_OUT = "Left out tonight"
"""How the library's reason starts for a target the telescope gave up."""

_LABELS = {
    "could not be aligned.": "Alignment failure",
    "could not be focused.": "Focus failure",
    "could not be guided.": "Guiding failure",
    "could not be photographed.": "Failed",
    "which the filter wheel does not have.": "No filter",
    "and the wheel cannot be read.": "No filter",
    "stays outside the altitude limits.": "Too low",
    "has no position.": "No position",
}
"""The label by how the reason of a given up target ends."""


_FILTER_NAMES = {"Luminance": "L", "Red": "R", "Green": "G", "Blue": "B", "Star Analyzer 200": "SPEC"}
"""The short names the apps show for the library's filter names."""


class DarkRow(BaseModel):
    """Dark frames the session takes after all the targets."""

    exposure_s: float = Field(description="The exposure of one frame, in seconds.")
    gain: int | None = None
    offset: int | None = None
    binning: int | None = None
    count: int = Field(description="Frames asked for: the largest count of any observation.")
    frames_taken: int = Field(description="Frames taken tonight.")


class Observation(LibraryObservation):
    """An observation as the apps read it."""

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
    left_out_label: str | None = Field(
        default=None,
        description='Why the night left it behind, in a word or two, such as "Skipped". `None` otherwise.',
    )
    expected_start_utc: datetime | None = Field(
        default=None,
        description="When it is expected to start. `None` outside tonight's package and when done.",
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
        default=None, description='The target not done at a fixed start, for ``"overlaps"``.'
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
    calibration_label: str | None = Field(
        default=None,
        description='Which calibration frames are missing, such as "No 600 s darks". `None` when none are.',
    )
    moon_distance_deg: float | None = Field(
        default=None,
        description=(
            "Degrees between the Moon and the target in the middle of its expected time or, without one, "
            "of the time it is high enough in full darkness. `None` outside tonight's package."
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


class ObservationPackage(LibraryPackage):
    """A night's package as the apps read it."""

    observations: list[Observation] = Field(default_factory=list)
    sunset_utc: datetime | None = Field(default=None, description="When the Sun sets before this night.")
    dark_starts_utc: datetime | None = Field(
        default=None, description="When it is fully dark (Sun 18 degrees down). `None` if it never is."
    )
    dark_ends_utc: datetime | None = Field(default=None, description="When full darkness ends.")
    sunrise_utc: datetime | None = Field(default=None, description="When the Sun rises after this night.")
    night_darks: list[DarkRow] = Field(
        default_factory=list, description="The dark frames of all observations, equal rows merged."
    )
    night_events: list[NightEvent] = Field(
        default_factory=list,
        description="The night in running order: before each target its gap and setup, the darks last.",
    )
    moon: NightMoon | None = Field(
        default=None, description="The Moon this night. `None` when the site is not known."
    )


def _left_out_label(observation: LibraryObservation) -> str | None:
    """Give the label of an observation.

    Returns
    -------
    label : `str` or `None`
        The label, or `None` when the night has not left it behind.
    """
    if observation.status != "incomplete":
        return None
    if observation.reason.startswith(_SKIPPED):
        return "Skipped"
    if not observation.reason.startswith(_LEFT_OUT):
        return None
    return next((label for end, label in _LABELS.items() if observation.reason.endswith(end)), "Left out")


def _calibration_label(observation: LibraryObservation) -> str | None:
    """Say which calibration frames are missing, in a few words.

    Returns
    -------
    label : `str` or `None`
        Such as ``"No L flats"`` or ``"No darks or flats"``, or `None`.
    """
    rows = getattr(observation, "missing_calibration", [])
    darks = {row.exposure_s for row in rows if row.frame_type == "DARK"}
    flats = {str(getattr(row.filter, "value", row.filter)) for row in rows if row.frame_type == "FLAT"}
    if darks and flats:
        return "No darks or flats"
    if darks:
        return f"No {next(iter(darks)):g} s darks" if len(darks) == 1 else "No darks"
    if flats:
        if len(flats) > 1:
            return "No flats"
        name = next(iter(flats))
        return f"No {_FILTER_NAMES.get(name, name)} flats"
    return None


def _night_darks(observations: list[LibraryObservation]) -> list[DarkRow]:
    """Merge the dark rows of a night, as the session takes them.

    Returns
    -------
    rows : `list` [`DarkRow`]
        One for each exposure, gain, offset and binning, with the largest
        count asked for.
    """
    merged: dict[tuple[float, int | None, int | None, int | None], DarkRow] = {}
    for observation in observations:
        plan = getattr(observation, "plan", None)
        remaining = getattr(observation, "remaining", None)
        for index, row in enumerate(getattr(plan, "exposures", [])):
            if getattr(row, "frame_type", None) != "DARK":
                continue
            left = remaining.exposures[index] if remaining is not None else None
            # With nothing left to take, every dark of the row is there.
            taken = left.frames_taken if left is not None else row.count
            key = (row.exposure_s, row.gain, row.offset, row.binning)
            known = merged.get(key)
            merged[key] = DarkRow(
                exposure_s=row.exposure_s,
                gain=row.gain,
                offset=row.offset,
                binning=row.binning,
                count=max(row.count, known.count if known else 0),
                frames_taken=max(min(taken, row.count), known.frames_taken if known else 0),
            )
    return sorted(merged.values(), key=lambda row: row.exposure_s)


def label_observation(observation: LibraryObservation) -> Observation:
    """Give an observation its label.

    Parameters
    ----------
    observation : `wayfindinglib.Observation`
        The library's record.

    Returns
    -------
    observation : `Observation`
        The same values, with ``left_out_label``.
    """
    values = {
        **dict(observation),
        "left_out_label": _left_out_label(observation),
        "calibration_label": _calibration_label(observation),
    }
    return Observation.model_construct(**values)


def label_package(package: LibraryPackage) -> ObservationPackage:
    """Give every observation of a package its label.

    Parameters
    ----------
    package : `wayfindinglib.ObservationPackage`
        The library's record.

    Returns
    -------
    package : `ObservationPackage`
        The same values, with labeled observations.
    """
    values = dict(package)
    values["observations"] = [label_observation(item) for item in package.observations]
    values["night_darks"] = _night_darks(package.observations)
    values["night_events"] = []
    return ObservationPackage.model_construct(**values)
