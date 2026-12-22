"""Purpose: Add, exclude and restore a target's frames.

Description: The owners of the `TargetFrames` calls that change which frames
a target uses:

- `add_and_measure_frames` brings files into the library and measures the new
  ones.
- `exclude_frames` moves frames the user does not want into the `_excluded`
  folder beside them, with the kind ``"by_hand"``.
- `restore_frames` moves excluded frames back and remembers that a person
  chose it, so the set-aside check of the next stack leaves them alone.

Both choices last. An excluded frame is no longer in the target's folders, so
no stack sees it. A restored frame carries a mark in its stored record
(``FrameRecord._kept_by_hand``) until it is excluded again.
"""

import logging
import os
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from astrometricslib.foundation.errors import InvalidArgumentError, NotFoundError
from astrometricslib.foundation.jobs.runner import registered_job
from astrometricslib.foundation.run_abandonment import RunAbandonedError
from astrometricslib.models.observatory_configuration import ObservatoryConfiguration
from astrometricslib.models.page import Page
from astrometricslib.models.target import FrameExclusion, FrameRecord, Target
from astrometricslib.pipelines.shared import target_records
from astrometricslib.pipelines.shared.target_frames import (
    FRAME_JOB_TYPE,
    add_frame_files,
    frame_records,
    frames_by_target,
    index_target,
)

logger = logging.getLogger(__name__)

__all__ = ["add_and_measure_frames", "exclude_frames", "restore_frames"]


def add_and_measure_frames(
    catalog: Any,
    target: Target,
    paths: Sequence[str | Path],
    *,
    configuration: ObservatoryConfiguration | None = None,
    calibration_library: Callable[[], Any],
    measured_at: datetime,
) -> Page[FrameRecord]:
    """Bring files into the library as frames of a target, and measure them.

    Parameters
    ----------
    catalog : `TargetCatalog`
        The target catalog's state.
    target : `Target`
        The target.
    paths : `Sequence` [`str` or `Path`]
        FITS files, or folders to search.
    configuration : `ObservatoryConfiguration`, optional
        The equipment the frames were taken with.
    calibration_library : `Callable`
        Gives the calibration library, whose bias frames the sky level needs.
    measured_at : `datetime`
        When the call is made, with a time zone. The measurements are dated
        with it.

    Returns
    -------
    frames : `Page` [`FrameRecord`]
        The records of the light frames added or updated.

    Raises
    ------
    RunAbandonedError
        If the job was cancelled. The frames added so far stay.

    Notes
    -----
    See `add_frame_files` for how a file is sorted into place, and the errors.
    A frame that cannot be measured is logged and stays in the library: a
    later run measures it.
    """
    from astrometricslib.pipelines.stacking.frame_measurement_run import record_target_frame_measurements

    with registered_job(job_type=FRAME_JOB_TYPE, target_id=target.id) as job:
        added = add_frame_files(catalog, target, paths, configuration=configuration)
        if not added:
            return added
        job.info(f"Added {len(added)} new frame(s) of {target.id} to the library. Measuring them.")
        try:
            record_target_frame_measurements(
                target,
                catalog._config,
                calibration_library(),
                measured_at,
                frames=list(added),
                save_target=lambda: target_records.save_quality_stamps(catalog, target),
            )
        except RunAbandonedError:
            raise
        except Exception:  # the frames are in the library, so a failed measurement must not fail the add
            logger.exception("The new frames of %s are in the library but could not be measured.", target.id)
        return added


def exclude_frames(catalog: Any, frames: Sequence[FrameRecord], reason: str) -> Page[FrameRecord]:
    """Set frames aside by hand.

    Parameters
    ----------
    catalog : `TargetCatalog`
        The target catalog's state.
    frames : `Sequence` [`FrameRecord`]
        Frames the target uses now.
    reason : `str`
        Why, in the user's words.

    Returns
    -------
    excluded : `Page` [`FrameRecord`]
        The frames that were moved, at their new paths, each with its
        ``exclusion``. A frame whose file could not be moved is left out and
        stays in use.

    Raises
    ------
    InvalidArgumentError
        If the reason is empty.
    NotFoundError
        If a frame is not one the target uses. No frame is moved then.
    """
    from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import BY_HAND_KIND, move_by_hand

    if not isinstance(reason, str) or not reason.strip():
        raise InvalidArgumentError("Give a reason for excluding the frames.")
    owners = frames_by_target(catalog, frame_records(frames))
    for owner, chosen in owners:
        used = {frame.path for frame in owner.frames}
        unknown = [frame.path for frame in chosen if frame.path not in used]
        if unknown:
            raise NotFoundError(
                f"{unknown[0]} is not a frame that {owner.id!r} uses.",
                details={"target": owner.id, "missing": unknown[:20]},
            )
    excluded: list[FrameRecord] = []
    for owner, chosen in owners:
        with registered_job(job_type=FRAME_JOB_TYPE, target_id=owner.id) as job:
            moved: set[str] = set()
            for frame in chosen:
                try:
                    new_path = move_by_hand(frame.path, reason.strip())
                except OSError as error:
                    logger.warning("Could not exclude %s: %s", frame.path, error)
                    continue
                moved.add(frame.path)
                record = frame.model_copy(deep=True)
                record.path = new_path
                record.exclusion = FrameExclusion(
                    kind=BY_HAND_KIND, reason=reason.strip(), original_path=frame.path
                )
                record._kept_by_hand = False
                excluded.append(record)
            owner.frames = [frame for frame in owner.frames if frame.path not in moved]
            target_records.mark_touched(catalog, owner.id)
            target_records.save_targets(catalog)
            job.info(f"Excluded {len(moved)} frame(s) of {owner.id} by hand: {reason.strip()}")
    return Page.of(excluded)


def restore_frames(catalog: Any, frames: Sequence[FrameRecord]) -> Page[FrameRecord]:
    """Move excluded frames back into their target, and keep them there.

    Parameters
    ----------
    catalog : `TargetCatalog`
        The target catalog's state.
    frames : `Sequence` [`FrameRecord`]
        Excluded frames, as ``frames.query(target, status="excluded")`` gives
        them.

    Returns
    -------
    restored : `Page` [`FrameRecord`]
        The target's records of the frames that went back, at their original
        paths. A frame whose original place is taken or not known stays where
        it is and is left out.

    Raises
    ------
    NotFoundError
        If a frame is not in one of its target's `_excluded` folders. No frame
        is moved then.
    """
    from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import (
        restore_set_aside_frames,
        target_folder_names,
    )
    from astrometricslib.pipelines.stacking.pre_processing.set_aside_listing import find_excluded_folders

    frames_path = str(catalog._config.get_frames_path())
    plans: list[tuple[Target, dict[str, set[str]]]] = []
    for owner, chosen in frames_by_target(catalog, frame_records(frames)):
        folders = {
            os.path.realpath(folder): folder
            for folder in find_excluded_folders(frames_path, target_folder_names(owner.id))
        }
        files_by_folder: dict[str, set[str]] = {}
        for frame in chosen:
            folder = os.path.realpath(os.path.dirname(frame.path))
            if folder not in folders or not os.path.exists(frame.path):
                raise NotFoundError(
                    f"{frame.path} is not an excluded frame of {owner.id!r}.", details={"path": frame.path}
                )
            files_by_folder.setdefault(folders[folder], set()).add(os.path.basename(frame.path))
        plans.append((owner, files_by_folder))
    restored: list[FrameRecord] = []
    for owner, files_by_folder in plans:
        with registered_job(job_type=FRAME_JOB_TYPE, target_id=owner.id) as job:
            back = {
                os.path.realpath(path)
                for folder, file_names in files_by_folder.items()
                for path in restore_set_aside_frames(folder, file_names)
            }
            if not back:
                continue
            index_target(catalog, owner)
            records = [frame for frame in owner.frames if os.path.realpath(frame.path) in back]
            for record in records:
                record._kept_by_hand = True
            target_records.mark_touched(catalog, owner.id)
            target_records.save_targets(catalog)
            job.info(f"Put back {len(records)} frame(s) of {owner.id}. The next stack keeps them.")
            restored.extend(records)
    return Page.of(restored)
