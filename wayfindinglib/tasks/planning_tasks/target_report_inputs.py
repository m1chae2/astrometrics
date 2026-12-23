"""Purpose: Read what the target dataset report needs about one target.

Description: `build_target_dataset_report` (in ``target_report_tasks.py``)
works on plain data. This module fetches the part that belongs to one target
and shapes it:

* the target's stored measurements and the capture settings they point at
  (``astrometrics.quality``);
* which capture setting each stack belongs to;
* the frame records' altitudes and sensor temperatures;
* the calibration library's rows;
* the stored night plans of the target.

What the whole library knows (the site, the efficiency references, the sky
models, the frame observations and which frames were set aside) is read by
the shared builder, ``analytics/result_quality/library_inputs.py``, which the
target report, the suggestions and the night review all use.

Only Planning-legal sources are read: the science library through its public
root, the Foundation analytics and models, and the butler. Nothing here
imports Control and nothing is written.

How a stack is tied to a capture setting
----------------------------------------
Stack rows carry no capture setting id. The rows of a stack run include one
``stacking.frame_weight`` row for each member frame, and the frame rows carry
the setting. A stack therefore belongs to the setting that most of its member
frames belong to (a tie goes to the lowest setting id). A stack of several
settings is noted. The stacks of an exposure group (``groups/<name>`` or
``<stack>#group-<n>-<seconds>s``) belong to the setting whose exposure
matches the group's exposure to within half a second, when only one does.
"""

from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from astrometricslib import CaptureSetting, ObservatoryConfiguration, Target
from astrometricslib.exceptions import AstrometricsError
from astrometricslib.parameters import DEFAULT_DARK_TEMPERATURE_TOLERANCE_C, resolve_parameter
from astrometricslib.reports import QualityMeasurement, SubjectLevel
from wayfindinglib.analytics.result_quality.capture_overheads import EXPOSURE_MATCH_SECONDS
from wayfindinglib.models.planning.observation_package import ChecklistItem

logger = logging.getLogger(__name__)

GROUP_STACK_PATTERN = re.compile(r"(?:/groups/|#group-)")
"""Marks the subject id of an exposure-group stack."""

GROUP_EXPOSURE_PATTERN = re.compile(r"#group-\d+-([0-9.]+)s$")
"""Reads the exposure from the subject id of a group with no stack file."""

SET_ASIDE_METRICS = (
    "frame.set_aside_sky_median_adu",
    "frame.sky_unevenness",
    "frame.pointing_offset_fraction",
    "frame.star_elongation",
    "frame.detected_region_count",
)
"""The frame rows that the stacker's set-aside step stores, or judges on."""

FRAME_WEIGHT_METRIC = "stacking.frame_weight"
GROUP_EXPOSURE_METRIC = "stacking.group_exposure_s"


@dataclass
class TargetRows:
    """The stored measurements of a target and what they point at.

    Attributes
    ----------
    rows : `list` [`QualityMeasurement`]
        The newest row for each subject, metric and channel, library stacks
        only (rows of subset stacks are left out).
    settings : `dict` [`int`, `CaptureSetting`]
        The capture settings the rows point at, by id.
    notes : `list` [`str`]
        Remarks made while reading, such as a stack of several settings.
    """

    rows: list[QualityMeasurement]
    settings: dict[int, CaptureSetting]
    notes: list[str] = field(default_factory=list)


def read_target_rows(astrometrics: Any, target_id: str) -> TargetRows:
    """Read a target's stored measurements and the settings they use.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle.
    target_id : `str`
        The target.

    Returns
    -------
    target_rows : `TargetRows`
        The rows and their capture settings. A library with no measurements
        gives empty lists.
    """
    rows = list(astrometrics.quality.records.query(target=Target(id=target_id), library_only=True))
    ids = sorted({
        row.subject.capture_setting_id for row in rows if row.subject.capture_setting_id is not None
    })
    settings = (
        {stored.id: stored.setting for stored in astrometrics.quality.records.get_capture_settings(ids)}
        if ids
        else {}
    )
    return TargetRows(rows=rows, settings=settings)


def setup_in_use(astrometrics: Any) -> ObservatoryConfiguration | None:
    """Find the setup that new frames will be taken with.

    It is the library's default configuration, which follows the equipment
    chosen in the app. Stacks of any other setup are not forecast, because
    tonight's frames would not go into them.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle.

    Returns
    -------
    setup : `ObservatoryConfiguration` or `None`
        The setup, or ``None`` when no default is set. Every setup then
        counts as in use.
    """
    return astrometrics.equipment.get_default()


_DEEP_SKY_DESIGNATION = re.compile(r"^(NGC|IC)[\s_]*\d", re.IGNORECASE)
"""An NGC or IC number at the start of a target id, such as "NGC 6888"."""


def is_star_target(target: Target) -> bool:
    """Say whether a target is a star or a body of the solar system.

    More exposure gives these no deeper picture, so they are not forecast. An
    NGC or IC object is never one: SIMBAD lists NGC 6888, the Crescent Nebula,
    as the star inside it. A target whose kind no catalog gave counts as a
    star when its name is not that of a cataloged deep-sky object.

    Parameters
    ----------
    target : `Target`
        The target.

    Returns
    -------
    is_star : `bool`
        `True` for a star, a planet, the Moon, the Sun or a comet.
    """
    category = target._category
    if category == "star":
        return not _DEEP_SKY_DESIGNATION.match(target.id.strip())
    return category == "solar_system" or (category is None and target._designation.value == "star")


def frame_altitudes(target: Target) -> dict[str, float]:
    """Read the altitude each light frame was taken at, by frame subject id.

    Parameters
    ----------
    target : `Target`
        The target, with its frame records.

    Returns
    -------
    altitudes : `dict` [`str`, `float`]
        The altitude of the pointing, in degrees, from the frame record. A
        frame with none is left out.
    """
    return {
        target._frame_subject_id(frame): float(frame.pointing.altitude_deg)
        for frame in target.frames
        if frame.pointing.altitude_deg is not None
    }


def frame_sensor_temperatures(target: Target) -> dict[str, float]:
    """Read the sensor temperature of each light frame, by frame subject id.

    Parameters
    ----------
    target : `Target`
        The target, with its frame records.

    Returns
    -------
    temperatures : `dict` [`str`, `float`]
        The temperature in degrees Celsius. A frame with none is left out.
    """
    return {
        target._frame_subject_id(frame): float(frame.capture.sensor_temperature_c)
        for frame in target.frames
        if frame.capture.sensor_temperature_c is not None
    }


# -----------------------------------------------------------------------------
# Stacks and settings
# -----------------------------------------------------------------------------


def _group_exposure(
    stack_id: str, rows_by_subject: Mapping[str, Sequence[QualityMeasurement]]
) -> float | None:
    """Find the exposure of an exposure-group stack.

    Parameters
    ----------
    stack_id : `str`
        The stack's subject id.
    rows_by_subject : `Mapping` [`str`, `Sequence` [`QualityMeasurement`]]
        The target's stack-level rows, by subject id.

    Returns
    -------
    exposure_s : `float` or `None`
        The stored group exposure, else the one written in the id, else
        ``None``.
    """
    for row in rows_by_subject.get(stack_id, ()):
        if row.metric == GROUP_EXPOSURE_METRIC and row.value is not None:
            return float(row.value)
    match = GROUP_EXPOSURE_PATTERN.search(stack_id)
    return float(match.group(1)) if match else None


def assign_stacks_to_settings(
    rows: Iterable[QualityMeasurement],
    settings: Mapping[int, CaptureSetting],
    member_frames_by_stack: Mapping[str, Sequence[str]],
) -> tuple[dict[str, int], list[str]]:
    """Tie each stack to the capture setting its frames belong to.

    Parameters
    ----------
    rows : `Iterable` [`QualityMeasurement`]
        The target's newest rows.
    settings : `Mapping` [`int`, `CaptureSetting`]
        The target's capture settings.
    member_frames_by_stack : `Mapping` [`str`, `Sequence` [`str`]]
        The member frames (their subject ids) of the newest run of each
        stack, from the ``stacking.frame_weight`` rows.

    Returns
    -------
    assignment, notes : `tuple`
        The setting id of each stack subject id that could be placed, and
        one sentence for each stack that holds more than one setting or that
        could not be placed.
    """
    frame_setting: dict[str, int] = {}
    stack_rows: dict[str, list[QualityMeasurement]] = defaultdict(list)
    for row in rows:
        if row.subject.level == SubjectLevel.FRAME and row.subject.capture_setting_id is not None:
            frame_setting[row.subject.subject_id] = row.subject.capture_setting_id
        elif row.subject.level == SubjectLevel.STACK and row.subject.variant is None:
            stack_rows[row.subject.subject_id].append(row)
    assignment: dict[str, int] = {}
    notes: list[str] = []
    for stack_id in sorted(stack_rows):
        if GROUP_STACK_PATTERN.search(stack_id):
            exposure = _group_exposure(stack_id, stack_rows)
            matches = sorted(
                setting_id
                for setting_id, setting in settings.items()
                if exposure is not None
                and setting.exposure_s is not None
                and abs(setting.exposure_s - exposure) <= resolve_parameter(EXPOSURE_MATCH_SECONDS).value
            )
            if len(matches) == 1:
                assignment[stack_id] = matches[0]
            else:
                notes.append(
                    f"The exposure-group stack {stack_id} could not be tied to one capture setting "
                    f"({len(matches)} settings match its exposure)."
                )
            continue
        members = member_frames_by_stack.get(stack_id, ())
        counts = Counter(frame_setting[frame_id] for frame_id in members if frame_id in frame_setting)
        if not counts:
            notes.append(
                f"The stack {stack_id} stored no member frames that carry a capture setting, so its rows "
                "belong to no setting."
            )
            continue
        best = max(sorted(counts), key=lambda setting_id: counts[setting_id])
        assignment[stack_id] = best
        if len(counts) > 1:
            notes.append(
                f"The stack {stack_id} holds frames of {len(counts)} capture settings; its rows are "
                f"assigned to the setting with most frames (id {best})."
            )
    return assignment, notes


# -----------------------------------------------------------------------------
# Calibration, checklists
# -----------------------------------------------------------------------------


def _calibration_row(row: Any) -> dict[str, Any]:
    """Write one calibration set as the calibration rule reads it.

    Parameters
    ----------
    row : `CalibrationSet`
        A set of ``calibration.query``.

    Returns
    -------
    row : `dict` [`str`, `Any`]
        ``camera``, ``gain``, ``offset``, ``binning``,
        ``temperature_c``, ``exposure_s``, ``filter`` and ``count``.
    """
    return {
        "camera": row.camera,
        "gain": row.gain,
        "offset": row.offset,
        "binning": row.binning,
        "temperature_c": row.sensor_temperature_c,
        "exposure_s": row.exposure_s,
        "filter": row.filter,
        "count": row.frame_count,
    }


def read_calibration_rows(
    astrometrics: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], float | None, str | None]:
    """Read the calibration library's dark and flat rows.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle.

    Returns
    -------
    darks, flats, tolerance, problem : `tuple`
        The dark and flat rows of ``calibration.query`` (see
        `_calibration_row`), the dark temperature tolerance the library
        matches darks with (degrees Celsius), and a sentence saying why they
        could not be read (``None`` when they could).
    """
    try:
        darks = [_calibration_row(row) for row in astrometrics.calibration.query("dark")]
        flats = [_calibration_row(row) for row in astrometrics.calibration.query("flat")]
    except (AstrometricsError, OSError) as error:
        return [], [], None, f"The calibration library could not be read: {error}"
    return darks, flats, resolve_parameter(DEFAULT_DARK_TEMPERATURE_TOLERANCE_C).value, None


def checklist_of_target(butler: Any, target_id: str) -> list[ChecklistItem]:
    """List the checklist items of the packages that a target is in.

    Parameters
    ----------
    butler : `DiskButler`
        The storage layer.
    target_id : `str`
        The target.

    Returns
    -------
    items : `list` [`ChecklistItem`]
        The items, oldest night first.
    """
    records = butler.read_plan()
    package_ids = {
        observation.package_id
        for observation in records.observations.values()
        if observation.target_id == target_id
    }
    packages = sorted(
        (package for package in records.packages.values() if package.id in package_ids),
        key=lambda package: package.night,
    )
    return [item for package in packages for item in package.checklist]


def median_or_none(values: Iterable[float | None]) -> float | None:
    """Take the median of the values that are not ``None``.

    Parameters
    ----------
    values : `Iterable` [`float` or `None`]
        The values.

    Returns
    -------
    median : `float` or `None`
        The median, or ``None`` when no value is given.
    """
    numbers = [float(value) for value in values if value is not None]
    return float(np.median(numbers)) if numbers else None
