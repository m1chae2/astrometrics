"""Purpose: Say what each frame of a target is doing in its stack.

Description: A frame is in one of four states:

* ``included``: it is in the library and was taken before the latest stack
  was made, so that stack used it (unless the stacker leaves it out for a
  reason it records elsewhere).
* ``flagged``: an included frame whose stars are stretched. Its stored star
  elongation (long axis over short axis) is at least the warning level
  (`STRETCHED_STAR_WARNING_ELONGATION`), but the set-aside check kept it,
  because it is not above the set-aside threshold of its session
  (`set_aside_elongation_limit`). The reason gives the three numbers. A
  stacked frame above the threshold (put back by hand, or in a session too
  small for the set-aside check to judge) is flagged too, and its reason says
  so.
* ``not_stacked``: it was taken after the latest stack was made, or the
  target has no stack yet.
* ``set_aside``: the stacker moved it into an `_excluded` folder. Such a frame
  is no longer part of the target's frame list, so it is listed from the
  folder, with the reason the stacker recorded.

A frame that was last measured before Siril gave the star shapes (definition
version 1) is judged by the limits of that version, against the frames of the
same version only.

The set-aside threshold is found again here the way the set-aside check found
it: the stacked light frames are split into the set-aside check's sessions
(`split_into_batches`), and each session's threshold comes from its frames'
stored elongations. The frames already set aside are no longer in the list,
so the session median can sit a little lower than when the stack was made.

`latest_stack_time` finds when the target's newest stack file was written,
the time a frame must be older than to be ``included``.
"""

import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from astrometricslib._internal.drivers.fits_access import frame_uses_color_filter_array
from astrometricslib.foundation.enums import FilterType
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.paths import existing_stack_path
from astrometricslib.models.quality.frame_status import FrameStatus, FrameStatusReport
from astrometricslib.models.target import FrameCapture, FrameExclusion, FrameRecord, Target
from astrometricslib.pipelines.shared.frame_grouping import frame_is_spectral
from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import (
    MINIMUM_FRAMES_TO_JUDGE,
    set_aside_elongation_limit,
    split_into_batches,
    stretched_star_warning,
)

__all__ = ["build_frame_statuses", "latest_stack_time", "set_aside_limits_by_path", "stretched_star_reason"]


def latest_stack_time(target: Target, stacks_path: str | None) -> float | None:
    """Find when the newest of a target's stack files was written.

    Every stack in the target's ``stacks`` counts. A stack whose file is on
    disk nowhere is a status (there is no stack), not an error.

    Parameters
    ----------
    target : `Target`
        The target.
    stacks_path : `str` or `None`
        The library's stacks folder, where an old record's stack is looked for.

    Returns
    -------
    stacked_at : `float` or `None`
        The newest stack file's modification time, in seconds since the Unix
        epoch, or `None` when the target has no stack on disk.
    """
    recorded = [configuration.stacked_image for configuration in target.stacks]
    paths = {existing_stack_path(path, stacks_path) for path in recorded}
    times = [os.path.getmtime(path) for path in paths if path]
    return max(times) if times else None


_CANNOT_RESTORE_NOTE = (
    "No excluded_frames.json entry records where this frame came from, "
    "so it cannot be restored automatically. Move it back by hand."
)
"""Said for a set-aside frame whose original place is not known."""


def _local_time_text(moment: datetime | None) -> str:
    """Write a start time as the observatory computer's local time.

    Parameters
    ----------
    moment : `datetime.datetime` or `None`
        The time in UTC.

    Returns
    -------
    text : `str`
        ``YYYY-MM-DD HH:MM:SS``, or an empty string when it is not known.
    """
    return "" if moment is None else moment.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _capture_fields(capture: FrameCapture) -> dict[str, Any]:
    """Give what a status says about how its frame was taken.

    Parameters
    ----------
    capture : `FrameCapture`
        The capture values of the frame.

    Returns
    -------
    fields : `dict` [`str`, `Any`]
        The camera, filter, date and exposure of a `FrameStatus`.
    """
    return {
        "camera": capture.camera or "",
        "filter": "None" if capture.filter is FilterType.NONE else capture.filter.name,
        "date": _local_time_text(capture.started_at),
        "exposure_s": capture.exposure_s,
    }


def set_aside_limits_by_path(
    frames: Sequence[FrameRecord],
    elongations: Mapping[str, float],
    colour_camera: Callable[[str], bool | None] = frame_uses_color_filter_array,
    *,
    earlier: bool = False,
) -> dict[str, tuple[float, float | None]]:
    """Find the warning level and set-aside threshold of each stacked frame.

    Parameters
    ----------
    frames : `Sequence` [`FrameRecord`]
        The frames that are in the stack. Spectroscopy frames are left out, as
        the set-aside check leaves them out.
    elongations : `Mapping` [`str`, `float`]
        The stored star elongation of each frame, by path, all of one
        definition version.
    colour_camera : `Callable`, optional
        Tells from a frame's file whether a colour camera took it (`None`
        when the header cannot be read). The first frame of each session is
        asked. Tests pass a stand-in.
    earlier : `bool`, optional
        Whether the elongations are of definition version 1.

    Returns
    -------
    limits : `dict` [`str`, `tuple` [`float`, `float` or `None`]]
        For each frame that has an elongation, by path: the elongation from
        which its stars count as stretched, and the set-aside threshold of its
        session. The threshold is `None` in a session with fewer than
        `MINIMUM_FRAMES_TO_JUDGE` frames, which the set-aside check does not
        judge.
    """
    lights = [frame for frame in frames if not frame_is_spectral(frame)]
    if not lights:
        return {}
    minimum_frames = resolve(MINIMUM_FRAMES_TO_JUDGE).value
    limits: dict[str, tuple[float, float | None]] = {}
    for batch in split_into_batches(lights):
        known = [frame.path for frame in batch if frame.path in elongations]
        if not known:
            continue
        in_color = bool(colour_camera(batch[0].path))
        limit = None
        if len(batch) >= minimum_frames:
            limit = set_aside_elongation_limit(
                [elongations[path] for path in known], in_color, earlier=earlier
            )
        limits.update(dict.fromkeys(known, (stretched_star_warning(in_color, earlier=earlier), limit)))
    return limits


def stretched_star_reason(elongation: float, warning: float, limit: float | None) -> str:
    """Say why a stacked frame is flagged, with its numbers.

    Parameters
    ----------
    elongation : `float`
        The frame's stored star elongation.
    warning : `float`
        The warning level (`stretched_star_warning`).
    limit : `float` or `None`
        The set-aside threshold of the frame's session, or `None` when the
        set-aside check does not judge the session.

    Returns
    -------
    reason : `str`
        For example "Stacked, but its stars are stretched: elongation 1.25,
        warning level 1.20, set-aside threshold 1.32."
    """
    words = f"Stacked, but its stars are stretched: elongation {elongation:.2f}, warning level {warning:.2f}"
    if limit is None:
        return f"{words}; its session is too small for the set-aside check to judge."
    if elongation > limit:
        return (
            f"{words}, above the set-aside threshold {limit:.2f} "
            "(put back by hand, or stacked before the check)."
        )
    return f"{words}, set-aside threshold {limit:.2f}."


def build_frame_statuses(
    frames: Iterable[FrameRecord],
    set_aside: Sequence[FrameRecord],
    stacked_at: float | None,
    elongations: Mapping[str, float] | None = None,
    colour_camera: Callable[[str], bool | None] = frame_uses_color_filter_array,
    earlier_elongations: Mapping[str, float] | None = None,
) -> FrameStatusReport:
    """Say what state each frame is in.

    Parameters
    ----------
    frames : `Iterable` [`FrameRecord`]
        The target's frame records.
    set_aside : `Sequence` [`FrameRecord`]
        The frames in the target's `_excluded` folders.
    stacked_at : `float` or `None`
        When the latest stack was written, in seconds since the Unix epoch,
        or `None` when there is none.
    elongations : `Mapping` [`str`, `float`], optional
        The stored star elongation of each frame, by path. A frame with none
        is never flagged.
    colour_camera : `Callable`, optional
        See `set_aside_limits_by_path`.
    earlier_elongations : `Mapping` [`str`, `float`], optional
        The elongation of definition version 1 of the frames that have no
        newer one.

    Returns
    -------
    report : `FrameStatusReport`
        One status per frame, then one per set-aside frame. A frame with no
        recorded time counts as taken before the stack.
    """
    frame_list = list(frames)
    stacked = [
        frame
        for frame in frame_list
        if stacked_at is not None
        and (frame.capture._started_unix is None or frame.capture._started_unix <= stacked_at)
    ]
    stacked_paths = {frame.path for frame in stacked}
    stretched: dict[str, tuple[float, float, float | None]] = {}
    for values, earlier in ((earlier_elongations or {}, True), (elongations or {}, False)):
        lowest_warning = min(stretched_star_warning(in_color, earlier=earlier) for in_color in (False, True))
        if not any(value >= lowest_warning for value in values.values()):
            continue
        for path, (warning, limit) in set_aside_limits_by_path(
            stacked, values, colour_camera, earlier=earlier
        ).items():
            if values[path] >= warning:
                stretched[path] = (float(values[path]), warning, limit)
    statuses: list[FrameStatus] = []
    for frame in frame_list:
        state, elongation, reason = "included", None, ""
        if frame.path not in stacked_paths:
            state = "not_stacked"
        elif frame.path in stretched:
            state, elongation = "flagged", stretched[frame.path][0]
            reason = stretched_star_reason(*stretched[frame.path])
        statuses.append(
            FrameStatus(
                path=frame.path,
                name=os.path.basename(frame.path),
                state=state,
                reason=reason,
                elongation=elongation,
                **_capture_fields(frame.capture),
            )
        )
    for record in set_aside:
        exclusion = record.exclusion or FrameExclusion()
        restorable = exclusion.original_path is not None
        statuses.append(
            FrameStatus(
                path=record.path,
                name=os.path.basename(record.path),
                state="set_aside",
                kind=exclusion.kind,
                reason=exclusion.reason,
                **_capture_fields(record.capture),
                original_path=exclusion.original_path,
                restorable=restorable,
                restore_note="" if restorable else _CANNOT_RESTORE_NOTE,
            )
        )
    return FrameStatusReport(frames=statuses, stacked_at=stacked_at)


def list_set_aside_frames_with_reasons(target: Target, config: Any) -> list[FrameRecord]:
    """List the frames in a target's `_excluded` folders, with reasons.

    The stacker moves frames with clouds or trailed stars into an `_excluded`
    folder and stores the move with the frame's quality rows. For each frame
    in those folders the reason comes from the stored rows if they carry the
    action taken, else from the folder's `excluded_frames.json` file, else it
    is empty. Nothing is moved, measured or
    written, and a library with no quality database gives the folder-based
    answer without creating one.

    Parameters
    ----------
    target : `Target`
        The target.
    config : `AppConfiguration`
        The settings: the frames folder and the quality database.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        One entry per frame file in an `_excluded` folder. Empty when none.
    """
    from astrometricslib._internal.drivers.quality_store import QualityStore, quality_database_path
    from astrometricslib.pipelines.stacking.metrics import FRAME_SET_ASIDE_SKY_MEDIAN
    from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import target_folder_names
    from astrometricslib.pipelines.stacking.pre_processing.set_aside_listing import (
        build_set_aside_records,
        find_excluded_folders,
    )

    folders = find_excluded_folders(str(config.get_frames_path()), target_folder_names(target.id))
    if not folders:
        return []
    store = QualityStore(quality_database_path(config))
    rows = store.query(metric=FRAME_SET_ASIDE_SKY_MEDIAN, target_id=target.id, latest_only=True)
    setting_ids = sorted({
        row.subject.capture_setting_id for row in rows if row.subject.capture_setting_id is not None
    })
    settings = store.get_capture_settings(setting_ids) if setting_ids else {}
    return build_set_aside_records(
        target.id, folders, rows, {key: value.exposure_s for key, value in settings.items()}
    )


def report_frame_statuses(target: Target, config: Any) -> FrameStatusReport:
    """Say what state each frame of a target is in, for a status column.

    Each frame of the target is ``not_stacked`` when it was taken after the
    newest stack file was written (or there is no stack), ``flagged`` when it
    is in the stack and its stored star elongation is at least the warning
    level but the set-aside check kept it, and ``included`` otherwise. The
    frames in the target's `_excluded` folders follow as ``set_aside``, with
    the stacker's kind and reason (`list_set_aside_frames_with_reasons`). The
    newest stack file is looked for among the imaging stack, the spectral
    stack and each saved stack configuration. Nothing is written.

    Parameters
    ----------
    target : `Target`
        The target.
    config : `AppConfiguration`
        The settings: the frames and stacks folders.

    Returns
    -------
    report : `FrameStatusReport`
        ``frames`` and ``stacked_at``.
    """
    from astrometricslib.pipelines.shared.quality.metrics import FRAME_STAR_ELONGATION
    from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import (
        stored_frame_values,
        stored_star_elongations,
    )
    from astrometricslib.utilities.frame_identity import frame_subject_id

    def by_path(stored: Mapping[str, float]) -> dict[str, float]:
        """Give the stored values of the target's frames by path.

        Returns
        -------
        values : `dict` [`str`, `float`]
            The frames that have a value.
        """
        ids = {frame.path: frame_subject_id(frame.path, target.id) for frame in target.frames}
        return {path: stored[subject_id] for path, subject_id in ids.items() if subject_id in stored}

    elongations = by_path(stored_star_elongations(target.id))
    earlier = by_path(stored_frame_values(target.id, FRAME_STAR_ELONGATION, 1))
    return build_frame_statuses(
        target.frames,
        list_set_aside_frames_with_reasons(target, config),
        latest_stack_time(target, str(config.get_stacks_path())),
        elongations,
        earlier_elongations={path: value for path, value in earlier.items() if path not in elongations},
    )
