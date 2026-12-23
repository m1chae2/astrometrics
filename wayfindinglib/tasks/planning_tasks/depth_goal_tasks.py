"""Purpose: Work out a target's depth goal status and keep its chosen level.

Description: `build_depth_goal_status` answers, for one target: which level
the person chose, how deep the newest library stack is, which level that
reaches, and how long it would take to reach the chosen one. The time comes
from the noise forecast of that stack (`stack_frames`), aimed at the noise
ratio that gives the missing depth. `depth_goal_met` is the short form the
suggestion refresh uses. `read_chosen_level` and `store_chosen_level` keep the
chosen level in wayfindinglib's own database (the ``target_depth_goal`` dataset
type), never in the configuration file.

`cached_depth_goal_status` keeps each target's status until the target's own
data, the chosen level, the equipment or the configuration change. A display
that asks again for an unchanged target gets its answer at once.
"""

import math
from dataclasses import dataclass
from typing import Any

from astrometricslib import Target
from astrometricslib.drivers import VersionedCache
from astrometricslib.exceptions import AstrometricsError, InvalidArgumentError
from astrometricslib.reports import SubjectLevel
from wayfindinglib.analytics.data_versions import depth_goal_data_version
from wayfindinglib.analytics.depth_goal import (
    DEFAULT_DEPTH_LEVEL,
    DEPTH_METRICS,
    DEPTH_UNITS,
    LEVEL_LABELS,
    LEVEL_ORDER,
    depth_kind_of_target,
    goal_depth,
    level_label,
    level_reached,
    noise_ratio_for_depth_gain,
    time_text,
)
from wayfindinglib.analytics.result_quality.capture_overheads import (
    estimate_capture_overheads,
    imaging_clock_seconds,
)
from wayfindinglib.analytics.result_quality.stack_frames import (
    BEST_CASE_TEXT,
    CHECK_CALIBRATION_TEXT,
    NORMALIZED_NOISE_METRIC,
    PINNED_STACK_METRICS,
    StackFrames,
    read_stack_frames,
)
from wayfindinglib.models.planning.depth_goal import (
    DepthGoalState,
    DepthGoalStatus,
    DepthKind,
    DepthLevel,
    DepthLevelOption,
    TargetDepthGoal,
)
from wayfindinglib.tasks.planning_tasks.planning_context import PlanningContext
from wayfindinglib.tasks.planning_tasks.target_report_inputs import setup_in_use

DEPTH_GOAL_CACHE_MAXIMUM_ENTRIES = 64
"""How many depth goal statuses are kept (one per target).

Design estimate: the library has
dozens of targets and a status is a few kilobytes, so 64 of them stay well
under a megabyte. Not measured."""

_DEPTH_GOAL_CACHE = VersionedCache(maximum_entries=DEPTH_GOAL_CACHE_MAXIMUM_ENTRIES)
"""The built statuses, each kept until the data behind it changes."""

LIBRARY_STACK_EXCLUDED_MARKERS = ("#group-", "/groups/")
"""Parts of a stack id that mark an exposure-group stack."""


@dataclass(frozen=True)
class DepthReading:
    """The depth of a target's newest library stack, or why there is none.

    Parameters
    ----------
    value : `float` or `None`
        The depth, or ``None`` when there is none.
    stacked : `bool`
        Whether the target has any library stack row of the noise metric.
    reason : `str`
        Why there is no value (empty with a value).
    stack_subject_id : `str`
        The stack the value came from (empty with no value).
    """

    value: float | None
    stacked: bool
    reason: str = ""
    stack_subject_id: str = ""


def coerce_level(level: DepthLevel | str) -> DepthLevel:
    """Turn a level or its text into a `DepthLevel`.

    Parameters
    ----------
    level : `DepthLevel` or `str`
        The level, or its value ("quick_look", "good", "deep").

    Returns
    -------
    level : `DepthLevel`
        The level.

    Raises
    ------
    InvalidArgumentError
        If the text is not a level.
    """
    try:
        return DepthLevel(level)
    except ValueError:
        choices = ", ".join(item.value for item in LEVEL_ORDER)
        raise InvalidArgumentError(f"The depth level must be one of: {choices}. Got {level!r}.") from None


def read_chosen_level(butler: Any, target_id: str) -> DepthLevel:
    """Read the level a person chose for a target.

    Parameters
    ----------
    butler : `DiskButler`
        The storage layer.
    target_id : `str`
        The target.

    Returns
    -------
    level : `DepthLevel`
        The stored level, or Standard when none was stored.
    """
    record = butler.get("target_depth_goal", {"id": target_id})
    return DEFAULT_DEPTH_LEVEL if record is None else record.level


def store_chosen_level(butler: Any, target_id: str, level: DepthLevel) -> None:
    """Keep the level a person chose for a target.

    Parameters
    ----------
    butler : `DiskButler`
        The storage layer.
    target_id : `str`
        The target.
    level : `DepthLevel`
        The level to keep.
    """
    butler.put(TargetDepthGoal(id=target_id, level=level), "target_depth_goal", {"id": target_id})


def read_target_depth(astrometrics: Any, target_id: str, kind: DepthKind) -> DepthReading:
    """Read the depth of a target's newest library stack.

    Only a row of the pinned definition version counts. Exposure-group stacks
    and subset stacks are not the library stack and are left out.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle (``quality.records.query``).
    target_id : `str`
        The target.
    kind : `DepthKind`
        Which depth to read.

    Returns
    -------
    reading : `DepthReading`
        The newest usable depth, or the reason there is none.
    """
    metric = DEPTH_METRICS[kind]
    pinned = PINNED_STACK_METRICS[metric]

    def library_rows(name: str) -> list[Any]:
        """Query the newest library-stack rows of one metric.

        Parameters
        ----------
        name : `str`
            The metric name.

        Returns
        -------
        rows : `list`
            The rows of the library stack, without group stacks.
        """
        found = astrometrics.quality.records.query(
            metric=name,
            level=SubjectLevel.STACK.value,
            target=Target(id=target_id),
            library_only=True,
            latest_only=True,
        )
        return [
            row
            for row in found
            if not any(marker in row.subject.subject_id for marker in LIBRARY_STACK_EXCLUDED_MARKERS)
        ]

    try:
        rows = library_rows(metric)
        stacked = bool(rows) or bool(library_rows(NORMALIZED_NOISE_METRIC))
    except (AstrometricsError, OSError) as error:
        return DepthReading(None, False, f"The depth could not be read: {error}")
    if not stacked:
        return DepthReading(None, False, "The target has no library stack.")
    usable = [row for row in rows if row.value is not None and row.definition_version == pinned]
    if usable:
        newest = max(usable, key=lambda row: row.measured_at)
        return DepthReading(float(newest.value), True, stack_subject_id=newest.subject.subject_id)
    wrong_version = [row for row in rows if row.definition_version != pinned]
    if wrong_version:
        return DepthReading(
            None, True, f"The stored depth is an older definition (version {pinned} is needed). Restack."
        )
    reason = next((row.reason for row in rows if row.reason), "")
    return DepthReading(None, True, reason or "The depth of the newest stack was not measured.")


def read_depth_kind(astrometrics: Any, target_id: str) -> tuple[DepthKind | None, str]:
    """Say which depth a library target is judged by.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle, for the target's stored object type.
    target_id : `str`
        The target.

    Returns
    -------
    kind, reason : `tuple` [`DepthKind` or `None`, `str`]
        See `depth_kind_of_target`. A target the library does not hold has no
        stored type, so it gets the unknown-type default.
    """
    target = astrometrics.targets.get(target_id)
    return depth_kind_of_target(Target(id=target_id) if target is None else target)


def depth_goal_met(astrometrics: Any, butler: Any, target_id: str) -> bool | None:
    """Say whether a target's image has reached its chosen level.

    Used by the suggestion refresh. It reads no forecast.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle.
    butler : `DiskButler`
        The storage layer, for the chosen level.
    target_id : `str`
        The target.

    Returns
    -------
    met : `bool` or `None`
        True when the depth meets the chosen level, False when it does not,
        and ``None`` when the target has no depth kind, cannot be read or has
        no depth (the older noise goal then applies).
    """
    try:
        kind, _reason = read_depth_kind(astrometrics, target_id)
    except AstrometricsError, OSError, ValueError:
        # The target cannot be read now; the older noise goal applies.
        return None
    if kind is None:
        return None
    reading = read_target_depth(astrometrics, target_id, kind)
    if reading.value is None:
        return None
    return reading.value >= goal_depth(kind, read_chosen_level(butler, target_id))


def _options(kind: DepthKind | None) -> list[DepthLevelOption]:
    """List every level with its depth for a kind.

    Parameters
    ----------
    kind : `DepthKind` or `None`
        The target's depth kind.

    Returns
    -------
    options : `list` [`DepthLevelOption`]
        One option per level.
    """
    return [
        DepthLevelOption(
            level=level,
            label=LEVEL_LABELS[level],
            goal_depth=None if kind is None else goal_depth(kind, level),
        )
        for level in LEVEL_ORDER
    ]


def read_stack(astrometrics: Any, target_id: str, stack_subject_id: str) -> StackFrames | None:
    """Read what the stack behind a depth holds.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The science library handle.
    target_id : `str`
        The target.
    stack_subject_id : `str`
        The stack's id in the measurement store.

    Returns
    -------
    stack : `StackFrames` or `None`
        The stack, or ``None`` when its frames are not known.
    """
    target = astrometrics.targets.get(target_id)
    if target is None:
        return None
    rows = astrometrics.quality.records.query(target=target, library_only=True)
    return next(
        (
            stack
            for stack in read_stack_frames(astrometrics, target, rows)
            if stack.stack_subject_id == stack_subject_id
        ),
        None,
    )


def build_depth_goal_status(
    target_id: str,
    *,
    astrometrics: Any,
    butler: Any,
) -> DepthGoalStatus:
    """Build a target's depth goal status.

    A target of unknown object type is judged by the point-source depth, and
    the status reason then says so.

    Parameters
    ----------
    target_id : `str`
        The target.
    astrometrics : `Astrometrics`
        The science library handle.
    butler : `DiskButler`
        The storage layer, for the chosen level.

    Returns
    -------
    status : `DepthGoalStatus`
        The status, with the sentence for a novice in ``message``.
    """
    status = _build_status(target_id, astrometrics=astrometrics, butler=butler)
    _kind, kind_reason = read_depth_kind(astrometrics, target_id)
    if kind_reason and kind_reason not in status.reason:
        status = status.model_copy(update={"reason": f"{status.reason} {kind_reason}".strip()})
    return status


def _build_status(
    target_id: str,
    *,
    astrometrics: Any,
    butler: Any,
) -> DepthGoalStatus:
    """Build a target's depth goal status, without the unknown-type note.

    Parameters
    ----------
    target_id : `str`
        The target.
    astrometrics : `Astrometrics`
        The science library handle.
    butler : `DiskButler`
        The storage layer, for the chosen level.

    Returns
    -------
    status : `DepthGoalStatus`
        The status, with the sentence for a novice in ``message``.
    """
    level = read_chosen_level(butler, target_id)
    kind, kind_reason = read_depth_kind(astrometrics, target_id)
    base: dict[str, Any] = {
        "target_id": target_id,
        "level": level,
        "level_label": LEVEL_LABELS[level],
        "options": _options(kind),
    }
    if kind is None:
        return DepthGoalStatus(
            **base,
            state=DepthGoalState.NO_DEPTH_GOAL,
            message="No depth goal for this object.",
            reason=kind_reason,
        )
    base.update(depth_kind=kind, depth_unit=DEPTH_UNITS[kind], goal_depth=goal_depth(kind, level))
    reading = read_target_depth(astrometrics, target_id, kind)
    if reading.value is None:
        if not reading.stacked:
            return DepthGoalStatus(
                **base,
                state=DepthGoalState.NOT_STACKED,
                message="Stack the frames to see the depth.",
                reason=reading.reason,
            )
        return DepthGoalStatus(
            **base,
            state=DepthGoalState.DEPTH_NOT_MEASURED,
            message="The depth of this image has not been measured yet. Restack the target to measure it.",
            reason=reading.reason,
        )
    reached = level_reached(kind, reading.value)
    base.update(current_depth=reading.value, reached_level=reached, reached_level_label=level_label(reached))
    if reading.value >= base["goal_depth"]:
        return DepthGoalStatus(
            **base,
            state=DepthGoalState.REACHED,
            message="Integration goal reached.",
        )
    stack = read_stack(astrometrics, target_id, reading.stack_subject_id)
    if stack is None:
        return DepthGoalStatus(
            **base,
            state=DepthGoalState.BELOW_GOAL,
            message="The time needed could not be forecast.",
            reason="The frames of this stack are not known. Restack the target.",
        )
    setup = setup_in_use(astrometrics)
    if setup is not None and stack.configuration_id != setup.id:
        return DepthGoalStatus(
            **base,
            state=DepthGoalState.BELOW_GOAL,
            message=f"No time estimate: this stack was not made with {setup.name}, the setup in use.",
        )
    added_s = stack.exposure_to_reach(noise_ratio_for_depth_gain(base["goal_depth"], reading.value))
    if stack.more_time_helps is False or added_s is None:
        return DepthGoalStatus(
            **base,
            state=DepthGoalState.WILL_NOT_HELP,
            message=(
                "Additional integration will reduce noise only slightly. "
                if stack.more_time_helps is False
                else "Additional integration helps, but cannot reach this goal: part of the noise stays. "
            )
            + CHECK_CALIBRATION_TEXT,
        )
    frames = math.ceil(added_s / stack.usual_exposure_s)
    seconds = imaging_clock_seconds(
        frames,
        stack.usual_exposure_s,
        estimate_capture_overheads(butler.get_all("ekos_session_context"), stack.usual_exposure_s),
    )
    best_case = stack.more_time_helps is None
    return DepthGoalStatus(
        **base,
        state=DepthGoalState.BELOW_GOAL,
        time_to_goal_s=seconds,
        frames_to_goal=frames,
        exposure_s=stack.usual_exposure_s,
        best_case=best_case,
        message=(
            f"At least {time_text(seconds)} more integration needed. {BEST_CASE_TEXT}"
            if best_case
            else f"About {time_text(seconds)} more integration needed."
        ),
    )


def cached_depth_goal_status(
    target_id: str,
    *,
    config: Any,
    astrometrics: Any,
    butler: Any,
) -> DepthGoalStatus:
    """Build a target's depth goal status, or give the one built before.

    The status is kept until a sign says an input changed: the target's own
    frames, stacks and measurements, the chosen level, the wayfinding records
    (for the download times), the equipment and the configuration (see
    `depth_goal_data_version`). A new frame, a new
    stack or a new level always gives a fresh status. The caller gets its own
    copy.

    Parameters
    ----------
    target_id : `str`
        The target.
    config : `AppConfiguration`
        The configuration, for the data version.
    astrometrics : `Astrometrics`
        The science library handle.
    butler : `DiskButler`
        The storage layer, for the chosen level.

    Returns
    -------
    status : `DepthGoalStatus`
        The status, with the sentence for a novice in ``message``.
    """
    try:
        library = str(config.get_library_path())
    except AttributeError, OSError, TypeError, ValueError:
        library = None

    def version() -> Any:
        """Work out the version of the status's inputs.

        Returns
        -------
        version : `Any`
            The version, or `None` when it cannot be worked out.
        """
        found = depth_goal_data_version(config, butler, astrometrics, target_id)
        if found is None:
            return None
        return (found, read_chosen_level(butler, target_id))

    def build() -> DepthGoalStatus:
        """Build the status without the cache.

        Returns
        -------
        status : `DepthGoalStatus`
            The status.
        """
        return build_depth_goal_status(target_id, astrometrics=astrometrics, butler=butler)

    if library is None:
        return build()
    return _DEPTH_GOAL_CACHE.get_or_build(("depth_goal", library, target_id), version, build)


def get_depth_goal(context: PlanningContext, target: Target) -> DepthGoalStatus:
    """Say how close a target's image is to its chosen depth level.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    target : `Target`
        The target.

    Returns
    -------
    status : `DepthGoalStatus`
        The chosen level, the newest stack's depth, the level it reaches, and
        the time to reach the chosen level.
    """
    return cached_depth_goal_status(
        target.id, config=context.config, astrometrics=context.astrometrics, butler=context.butler
    )


def set_depth_goal(context: PlanningContext, target: Target, level: DepthLevel | str) -> DepthGoalStatus:
    """Choose a target's depth level and return the new status.

    Parameters
    ----------
    context : `PlanningContext`
        The shared planning state.
    target : `Target`
        The target.
    level : `DepthLevel` or `str`
        ``"quick_look"``, ``"good"`` or ``"deep"``.

    Returns
    -------
    status : `DepthGoalStatus`
        The status for the new level.
    """
    store_chosen_level(context.butler, target.id, coerce_level(level))
    return get_depth_goal(context, target)
