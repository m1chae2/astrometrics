"""Purpose: Say what each frame of a target is doing in its stack.

Description: A frame is in one of three states:

* ``included``: it is in the library and was taken before the latest stack
  was made, so that stack used it (unless the stacker leaves it out for a
  reason it records elsewhere). A frame the set-aside check kept is
  included, however stretched its stars are.
* ``not_stacked``: it was taken after the latest stack was made, or the
  target has no stack yet.
* ``set_aside``: the stacker moved it into an `_excluded` folder. Such a frame
  is no longer part of the target's frame list, so it is listed from the
  folder, with the reason the stacker recorded.

Each frame also gives its stored star elongation (long axis over short
axis) when one is stored: a measurement, not a judgement. The stack as a
whole is judged by its own "stretched stars" check.

`latest_stack_time` finds when the target's newest stack file was written,
the time a frame must be older than to be ``included``.
"""

import os
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from astrometricslib.foundation.enums import FilterType
from astrometricslib.foundation.paths import existing_stack_path
from astrometricslib.models.quality.frame_status import FrameStatus, FrameStatusReport
from astrometricslib.models.target import FrameCapture, FrameExclusion, FrameRecord, Target

__all__ = ["build_frame_statuses", "latest_stack_time"]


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


def build_frame_statuses(
    frames: Iterable[FrameRecord],
    set_aside: Sequence[FrameRecord],
    stacked_at: float | None,
    elongations: Mapping[str, float] | None = None,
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
        The stored star elongation of each frame, by path.

    Returns
    -------
    report : `FrameStatusReport`
        One status per frame, then one per set-aside frame. A frame with no
        recorded time counts as taken before the stack.
    """
    frame_list = list(frames)
    stored = elongations or {}
    statuses: list[FrameStatus] = []
    for frame in frame_list:
        state = "included"
        if stacked_at is None or (
            frame.capture._started_unix is not None and frame.capture._started_unix > stacked_at
        ):
            state = "not_stacked"
        statuses.append(
            FrameStatus(
                path=frame.path,
                name=os.path.basename(frame.path),
                state=state,
                elongation=stored.get(frame.path),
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
    newest stack file was written (or there is no stack), and ``included``
    otherwise. The frames in the target's `_excluded` folders follow as
    ``set_aside``, with the stacker's kind and reason
    (`list_set_aside_frames_with_reasons`). The newest stack file is looked for
    among the imaging stack, the spectral stack and each saved stack
    configuration. Nothing is written.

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

    # A frame that was never measured again keeps the value of definition
    # version 1; a newer value wins.
    return build_frame_statuses(
        target.frames,
        list_set_aside_frames_with_reasons(target, config),
        latest_stack_time(target, str(config.get_stacks_path())),
        by_path(stored_frame_values(target.id, FRAME_STAR_ELONGATION, 1))
        | by_path(stored_star_elongations(target.id)),
    )
