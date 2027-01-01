"""Purpose: Say which pictures belong to each stack, and what became of them.

Description: A target has one stack for each setup (camera and optic) and
filter. A stack's pictures are those of its setup and filter. Of these, the
ones in the stack are the ones the run that made it gave a weight, stored as
one ``stacking.frame_weight`` row each. The run's job says which it left out.
The File Browser's statuses, the frame status timeline and the chart of signal
and exposure all read a stack's pictures here, so they agree.
"""

import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from astrometricslib.drivers import existing_stack_path
from backend.services.data.stack_kinds import find_stack, known_configurations, stack_setup

_FRAMES_STACKED_METRIC = "stacking.frames_stacked_count"
_FRAME_WEIGHT_METRIC = "stacking.frame_weight"

_NOT_STACKED = {"state": "not_stacked", "reason": ""}
"""A picture that no stack has."""


def stack_of_file(astrometrics: Any, target: Any, stack_path: str) -> Any | None:
    """Find the stack of a target behind a file the app lists.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.
    target : `Target`
        The target.
    stack_path : `str`
        The stack's file.

    Returns
    -------
    stack : `Stack` or `None`
        The entry of ``target.stacks``, or `None` when the file is no stack of
        the target.
    """
    stack = find_stack(target, stack_path)
    if stack is not None:
        return stack
    # An old record may name the place the stack was in before.
    get_stacks_path = getattr(getattr(astrometrics, "config", None), "get_stacks_path", None)
    folder = str(get_stacks_path()) if callable(get_stacks_path) else None
    return next(
        (entry for entry in target.stacks if existing_stack_path(entry.stacked_image, folder) == stack_path),
        None,
    )


def _camera_and_optic(camera: str | None, focal_length_mm: float | None) -> tuple[str, int | None]:
    """Write a camera and a focal length so two spellings of one setup match.

    Returns
    -------
    key : `tuple`
        The camera's letters and digits, and the whole millimeters.
    """
    name = re.sub(r"[^a-z0-9]", "", (camera or "").lower())
    return name, None if focal_length_mm is None else round(float(focal_length_mm))


def _frames_of_setup(configurations: list[Any], target: Any, stack: Any, records: list[Any]) -> list[Any]:
    """Pick the pictures taken with a stack's setup and filter.

    A picture names its setup by the same id as the stack. A set-aside picture
    has no id, so it is matched by its camera and focal length.

    Parameters
    ----------
    configurations : `list` [`ObservatoryConfiguration`]
        The stored configurations.
    target : `Target`
        The target.
    stack : `Stack`
        The stack. One with no setup takes every setup, and one with no
        filter (a mix) takes every filter.
    records : `list` [`FrameRecord`]
        The pictures to pick from.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The pictures of the stack's setup and filter.
    """
    of_filter = [r for r in records if stack.filter is None or r.capture.filter == stack.filter]
    if not stack.configuration_id:
        return of_filter
    setup = stack_setup(stack, configurations)
    same_optics = {
        _camera_and_optic(frame.capture.camera, frame.capture.focal_length_mm)
        for frame in target.frames
        if frame.configuration_id == stack.configuration_id
    }
    same_optics.add(_camera_and_optic(setup.camera, setup.focal_length_mm))
    return [
        record
        for record in of_filter
        if record.configuration_id == stack.configuration_id
        or (
            not record.configuration_id
            and _camera_and_optic(record.capture.camera, record.capture.focal_length_mm) in same_optics
        )
    ]


def frames_given_to(astrometrics: Any, target: Any, stack: Any) -> list[Any]:
    """List the pictures that could have been given to a stack's run.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.
    target : `Target`
        The target.
    stack : `Stack`
        The stack.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The target's pictures of the stack's setup and filter taken before it
        was made. Set-aside pictures are not among them.
    """
    return _taken_before(
        stack, _frames_of_setup(known_configurations(astrometrics), target, stack, list(target.frames))
    )


def _taken_before(stack: Any, records: list[Any]) -> list[Any]:
    """Keep the pictures that had been taken when a stack was made.

    A picture with no start time, or a stack with no date, counts.

    Parameters
    ----------
    stack : `Stack`
        The stack.
    records : `list` [`FrameRecord`]
        The pictures to pick from.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The pictures taken before the stack was made.
    """
    made_at = stack.created_at
    return [
        frame
        for frame in records
        if made_at is None or frame.capture.started_at is None or frame.capture.started_at <= made_at
    ]


def frames_set_aside_from(astrometrics: Any, target: Any, stack: Any, given: list[Any]) -> list[Any]:
    """List the set-aside pictures that belong with a stack's pictures.

    A set-aside picture is no longer among the target's frames. Each is named
    once, by the place it was moved from, and one that `given` already holds
    at that place is not listed again. A picture put back since is among the
    target's frames again, so it is in `given`, not here.

    The library does not say when a picture was set aside, so every one taken
    before the stack was made counts, also one set aside after it.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.
    target : `Target`
        The target.
    stack : `Stack`
        The stack.
    given : `list` [`FrameRecord`]
        What `frames_given_to` gave for the stack.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The set-aside pictures of the stack's setup and filter.
    """
    excluded = list(astrometrics.targets.frames.query(target, status="excluded").items)
    known = {frame.path for frame in given}
    by_place = {
        (frame.exclusion.original_path if frame.exclusion else None) or frame.path: frame
        for frame in _taken_before(
            stack, _frames_of_setup(known_configurations(astrometrics), target, stack, excluded)
        )
    }
    return [frame for place, frame in by_place.items() if place not in known]


def _weight_rows(astrometrics: Any, target: Any) -> tuple[list[Any], list[Any]]:
    """Read the stored rows that tie pictures to the target's stacks.

    Returns
    -------
    counts : `list`
        One row for each stack, naming the run that made it.
    weights : `list`
        One row for each picture that a run stacked.
    """
    query = astrometrics.quality.records.query
    return (
        query(metric=_FRAMES_STACKED_METRIC, level="stack", target=target).items,
        query(metric=_FRAME_WEIGHT_METRIC, level="frame", target=target).items,
    )


def _weighed(stack: Any, records: list[Any], counts: list[Any], weights: list[Any]) -> list[Any]:
    """Pick the pictures that the run which made a stack gave a weight.

    A subject id is the target's id and the file's place below the target's
    folder, so a file is named when its path ends with that place.

    Parameters
    ----------
    stack : `Stack`
        The stack.
    records : `list` [`FrameRecord`]
        The pictures to pick from.
    counts, weights : `list`
        The rows `_weight_rows` read.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The weighed pictures.
    """
    stack_file = f"/{stack.stacked_image.replace(os.sep, '/')}"
    runs = {
        row.run_id for row in counts if stack_file.endswith(f"/{row.subject.subject_id.split('/', 1)[-1]}")
    }
    places = {row.subject.subject_id.split("/", 1)[-1] for row in weights if row.run_id in runs}
    if not places:
        return []
    weighed = []
    for record in records:
        parts = record.path.replace(os.sep, "/").split("/")
        if any("/".join(parts[start:]) in places for start in range(len(parts))):
            weighed.append(record)
    return weighed


def frames_in_stack(astrometrics: Any, target: Any, stack: Any) -> list[Any]:
    """List the pictures that are in a stack.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.
    target : `Target`
        The target.
    stack : `Stack`
        The stack.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The target's records of those pictures. Empty when the run that made
        the stack stored no weights (a spectrum, or an old stack).
    """
    of_setup = _frames_of_setup(known_configurations(astrometrics), target, stack, list(target.frames))
    return _weighed(stack, of_setup, *_weight_rows(astrometrics, target))


def known_pictures(astrometrics: Any, target: Any, stack: Any, job: Any | None) -> list[Any]:
    """List the pictures of a stack only when they number what it holds.

    A stack with no stored weights (a spectrum, or an old stack) has the
    pictures its run could be given, without those its job left out, when
    their number is the stack's own.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.
    target : `Target`
        The target.
    stack : `Stack`
        The stack.
    job : `JobSummary` or `None`
        The job that made the stack, or `None` when it is no longer kept.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The stack's pictures, or an empty list when they are not known.
    """
    pictures = frames_in_stack(astrometrics, target, stack)
    if len(pictures) != stack.frames_stacked:
        kept = (job.output_metrics or {}) if job is not None else {}
        left_out = {row["path"] for row in kept.get("frames_left_out") or []}
        given = frames_given_to(astrometrics, target, stack)
        pictures = [frame for frame in given if frame.path not in left_out]
    return pictures if len(pictures) == stack.frames_stacked else []


def _left_out(astrometrics: Any, stack: Any, members: set[str], earlier: list[str]) -> dict[str, str]:
    """Say which pictures the run that made a stack left out of it.

    The run's job names some with a reason. It also says how many pictures it
    was given. When that number is the pictures in the stack, the named ones,
    and every other earlier picture of the setup, those others were left out
    too.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.
    stack : `Stack`
        The stack.
    members : `set` [`str`]
        The pictures in the stack.
    earlier : `list` [`str`]
        The pictures of the stack's setup and filter taken before it was made.

    Returns
    -------
    left_out : `dict` [`str`, `str`]
        The reason by picture, empty when the job names none. Pictures that
        may never have been given to the run are not listed.
    """
    job = astrometrics.jobs.get(stack.job_id) if stack.job_id else None
    kept = (job.output_metrics or {}) if job is not None else {}
    named = {row["path"]: row["reason"] for row in kept.get("frames_left_out") or []}
    left_out = {path: named[path] for path in earlier if path in named}
    others = [path for path in earlier if path not in members and path not in left_out]
    submitted = kept.get("frames_submitted")
    # A job that made several stacks counts another one's pictures.
    if submitted is not None and kept.get("frames_stacked") == stack.frames_stacked:
        if submitted - len(members - left_out.keys()) - len(left_out) == len(others):
            left_out.update(dict.fromkeys(others, ""))
    return left_out


def _states_in_stack(
    astrometrics: Any,
    stack: Any,
    of_setup: list[Any],
    rows: tuple[list[Any], list[Any]],
    statuses: dict[str, dict[str, Any]],
) -> dict[str, dict[str, str]]:
    """Say what one stack made of each picture of its setup and filter.

    A stack with no stored weights counts every picture taken before it was
    made.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.
    stack : `Stack`
        The stack.
    of_setup : `list` [`FrameRecord`]
        The pictures of its setup and filter.
    rows : `tuple`
        The rows `_weight_rows` read.
    statuses : `dict` [`str`, `dict`]
        The library's status of each picture, by path.

    Returns
    -------
    states : `dict` [`str`, `dict` [`str`, `str`]]
        The ``state`` and ``reason`` by path: ``set_aside``, ``left_out``,
        ``included`` or ``not_stacked``.
    """
    pictures = [record for record in of_setup if record.path in statuses]
    live = [record for record in pictures if statuses[record.path]["state"] != "set_aside"]
    made_at = stack.created_at
    earlier = [
        record.path
        for record in live
        if made_at is None or record.capture.started_at is None or record.capture.started_at <= made_at
    ]
    members = {record.path for record in _weighed(stack, live, *rows)}
    if not members:
        members = (
            set(earlier)
            if made_at is not None
            else {record.path for record in live if statuses[record.path]["state"] != "not_stacked"}
        )
    left_out = _left_out(astrometrics, stack, members, earlier)
    states = {}
    for record in pictures:
        status = statuses[record.path]
        if status["state"] == "set_aside":
            state, reason = "set_aside", status.get("reason", "")
        elif record.path in left_out:
            state, reason = "left_out", left_out[record.path]
        elif record.path not in members:
            state, reason = "not_stacked", ""
        else:
            state, reason = "included", ""
        states[record.path] = {"state": state, "reason": reason}
    return states


def judge_by_stacks(
    astrometrics: Any,
    target: Any,
    report: dict[str, Any],
    listed_path: Callable[[str], str | None],
) -> dict[str, Any]:
    """Judge each picture of a target by the stack of its own setup and filter.

    The library's statuses count every picture up to the target's newest
    stack. Here each picture is judged by the newest stack that holds its
    setup and filter, and every stack also says what it made of its own
    pictures, for a screen that shows that stack.

    Parameters
    ----------
    astrometrics : `Astrometrics`
        The library.
    target : `Target`
        The target.
    report : `dict`
        The library's statuses of every picture of the target.
    listed_path : `Callable`
        Gives the file the app lists for a stack's recorded path, or `None`
        when it is not on disk.

    Returns
    -------
    report : `dict`
        The statuses, with ``stack_pictures``: for each listed stack file, the
        ``state`` and ``reason`` of each of its pictures by path. A target
        with no listed stack keeps the library's statuses.
    """
    stacks = [(stack, listed_path(stack.stacked_image)) for stack in target.stacks]
    stacks = [(stack, path) for stack, path in stacks if path]
    if not stacks:
        return {**report, "stack_pictures": {}}
    # The last one wins: a stack that names its setup over one that does not,
    # then the newer one.
    floor = datetime.min.replace(tzinfo=UTC)
    stacks.sort(key=lambda entry: (bool(entry[0].configuration_id), entry[0].created_at or floor))
    records = list(target.frames)
    if any(frame["state"] == "set_aside" for frame in report["frames"]):
        records += list(astrometrics.targets.frames.query(target, status="excluded").items)
    statuses = {frame["path"]: frame for frame in report["frames"]}
    configurations = known_configurations(astrometrics)
    rows = _weight_rows(astrometrics, target)
    stack_pictures = {}
    own: dict[str, dict[str, str]] = {}
    for stack, path in stacks:
        of_setup = _frames_of_setup(configurations, target, stack, records)
        stack_pictures[path] = _states_in_stack(astrometrics, stack, of_setup, rows, statuses)
        own.update(stack_pictures[path])
    frames = []
    for frame in report["frames"]:
        if frame["state"] != "set_aside":
            judged = own.get(frame["path"], _NOT_STACKED)
            frame = {**frame, **judged}
        frames.append(frame)
    return {**report, "frames": frames, "stack_pictures": stack_pictures}
