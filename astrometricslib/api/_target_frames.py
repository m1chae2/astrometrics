"""Purpose: `TargetFrames`, the frame records of the library's targets.

Description: `TargetFrames` is ``Astrometrics.targets.frames``. It lists a
target's frames, adds and measures new files, reads the folders again,
excludes and restores frames, deletes frame files and reports the frames'
place in the stack. Each method is a thin wrapper of one owner function, which
it names: the ones that only keep the records in
`astrometricslib.pipelines.shared.target_frames`, and the ones that measure
frames or read the set-aside folders in `astrometricslib.pipelines.stacking`.
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from astrometricslib.foundation.arguments import TimeInput
from astrometricslib.foundation.enums import FilterType
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.delete_result import DeleteResult
from astrometricslib.models.observatory_configuration import ObservatoryConfiguration
from astrometricslib.models.page import Page
from astrometricslib.models.quality.frame_status import FrameStatusReport
from astrometricslib.models.reindex_report import ReindexReport
from astrometricslib.models.target import FrameRecord, Target

if TYPE_CHECKING:
    from astrometricslib.api.targets import TargetCatalog

__all__ = ["TargetFrames"]


def _check_target(target: Target) -> Target:
    """Refuse a subject that is not a `Target`.

    Parameters
    ----------
    target : `Target`
        The subject a method was given.

    Returns
    -------
    target : `Target`
        The same target.

    Raises
    ------
    InvalidArgumentError
        If ``target`` is not a `Target` (an id goes through
        ``targets.get`` first).
    """
    if not isinstance(target, Target):
        raise InvalidArgumentError("Pass the Target itself; turn an id into one with targets.get(id).")
    return target


class TargetFrames:
    """List, add, reindex, delete, exclude and restore a target's frames.

    Parameters
    ----------
    catalog : `TargetCatalog`
        The target catalog the frames belong to.
    """

    def __init__(self, catalog: TargetCatalog) -> None:
        self._catalog = catalog

    def query(
        self,
        target: Target,
        *,
        night: str | date | None = None,
        since: TimeInput | None = None,
        until: TimeInput | None = None,
        filter: FilterType | str | None = None,
        configuration: ObservatoryConfiguration | None = None,
        status: Literal["included", "excluded"] = "included",
        order_by: Literal["newest", "name"] | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> Page[FrameRecord]:
        """List a target's frames, oldest first.

        A filter that is left out hides nothing, so spectral frames are listed
        too, and the ``total`` is the number of ``target.frames``. The page is
        what a pipeline's ``frames=`` argument takes; a stack takes frames of
        one kind, so give it a page of one filter. To pick by another setting,
        choose from the page, as in
        ``[frame for frame in page if frame.capture.gain == 100]``.

        Owner: astrometricslib.pipelines.stacking.frame_queries.query_frames

        Parameters
        ----------
        target : `Target`
            The target.
        night : `str` or `date`, optional
            Only frames of this observing night, ``YYYY-MM-DD`` (the local
            date after a 12-hour shift).
        since, until : `str`, `datetime` or `Time`, optional
            Only frames that began from ``since`` to ``until``; ISO 8601 text
            with no offset means UTC.
        filter : `FilterType` or `str`, optional
            Only frames taken through this filter, such as ``"L"`` or
            ``"SPEC"`` (the spectroscopy grating), ignoring case.
        configuration : `ObservatoryConfiguration`, optional
            Only frames taken with this equipment (from
            ``astrometrics.equipment``).
        status : `str`, optional
            ``"included"`` (the default), the frames the target uses, or
            ``"excluded"``, the frames the stacker or a person set aside. An
            excluded frame says why in its ``exclusion``: the ``kind``, the
            ``reason`` and the ``original_path``, which is `None` for a frame
            that cannot be put back.
        order_by : `str`, optional
            ``"newest"`` or ``"name"``. Left out, oldest first.
        limit : `int` or `None`, optional
            The most frames to return. `None` (the default) returns every
            match, and 0 only counts them.
        offset : `int`, optional
            How many matches to skip first. Defaults to 0.

        Returns
        -------
        frames : `Page` [`FrameRecord`]
            The matching frames. A frame with no start time comes last, and a
            night or a time range leaves it out.

        Notes
        -----
        Raises `InvalidArgumentError` if a time cannot be read, a choice is
        unknown, or ``limit`` or ``offset`` is out of range.
        """
        from astrometricslib.pipelines.stacking.frame_queries import query_frames

        return query_frames(
            _check_target(target),
            self._catalog._config,
            night=night,
            since=since,
            until=until,
            filter=filter,
            configuration=configuration,
            status=status,
            order_by=order_by,
            limit=limit,
            offset=offset,
        )

    def add(
        self,
        target: Target,
        paths: Sequence[str | Path],
        *,
        configuration: ObservatoryConfiguration | None = None,
    ) -> Page[FrameRecord]:
        """Bring files into the library as frames of a target and measure them.

        A file or folder that is not yet where the library keeps light
        frames (``lights/<target>/<telescope>/<camera>``) is sorted into
        place: a light frame goes under the target, a dark, bias or flat
        frame to the calibration folders, and frames set aside by the
        stacker are skipped. A file already in place stays where it is.
        Each light frame is then indexed from its header, matched to its
        observatory configuration and measured (the width and shape of its
        stars, the sky and the saturation). A finished picture (``.jpg``,
        ``.png``) is not a frame and is refused.

        Measuring takes about 12 seconds of one processor core for each frame.
        It runs in four worker processes, so a script that calls this must
        keep its top-level code under ``if __name__ == "__main__":``. A frame
        that cannot be measured is in the library all the same.

        Owner:
            astrometricslib.pipelines.stacking.frame_changes.add_and_measure_frames

        Parameters
        ----------
        target : `Target`
            The target the light frames belong to.
        paths : `Sequence` [`str` or `Path`]
            FITS files, or folders to search.
        configuration : `ObservatoryConfiguration`, optional
            The equipment the frames were taken with; its telescope names the
            library folder light frames are moved into. Left out, the
            settings' main telescope.

        Returns
        -------
        frames : `Page` [`FrameRecord`]
            The records of the light frames added or updated.

        Notes
        -----
        Raises `InvalidArgumentError` if ``paths`` is one string or names a
        picture.
        Raises `NotFoundError` if a path does not exist.
        """
        from astrometricslib.pipelines.stacking.frame_changes import add_and_measure_frames

        return add_and_measure_frames(
            self._catalog,
            _check_target(target),
            paths,
            configuration=configuration,
            calibration_library=self._catalog._calibration_library,
            measured_at=datetime.now(UTC),
        )

    def reindex(self, target: Target | None = None, *, prune_missing: bool = False) -> ReindexReport:
        """Read the frames folder again and index what changed, then save.

        With a target, its folders are read: new frames are added, and the
        header of each listed frame whose file changed is read again. Without
        one, every target folder under the frames folder's ``lights`` folder
        is read, and a target is created for each folder that has none. The
        new frames are not measured (``quality.frames.record`` does that);
        `add` measures what it brings in.

        Owner:
            astrometricslib.pipelines.shared.target_frames.reindex_frame_records

        Parameters
        ----------
        target : `Target`, optional
            The target. `None` (the default) means every target folder.
        prune_missing : `bool`, optional
            Also remove the records of files that no longer exist. Defaults
            to `False`. No file is ever removed.

        Returns
        -------
        report : `ReindexReport`
            ``added``, ``updated`` and ``removed`` hold frame paths, and
            ``job`` the job that recorded the work.
        """
        from astrometricslib.pipelines.shared.target_frames import reindex_frame_records

        return reindex_frame_records(
            self._catalog, None if target is None else _check_target(target), prune_missing=prune_missing
        )

    def delete(self, frames: Sequence[FrameRecord], *, token: str | None = None) -> DeleteResult:
        """Delete frame files, their records and their stored measurements.

        It always asks first: the first call deletes nothing, lists the files
        and gives a token, and the call with that token deletes them. This is
        the only call that removes a frame file, and it cannot be undone.
        Stacks and results are never touched.

        Owner: astrometricslib.pipelines.shared.target_frames.delete_frames

        Parameters
        ----------
        frames : `Sequence` [`FrameRecord`]
            The frames, included or excluded, as `query` gives them.
        token : `str`, optional
            The token of the list the first call gave.

        Returns
        -------
        result : `DeleteResult`
            ``outcome`` (``"needs_token"`` or ``"deleted"``), ``items`` (the
            files), ``token``, ``failed`` (each file that could not be
            removed, with the reason) and ``job``. A file that was already
            gone counts as deleted.

        Notes
        -----
        Raises `InvalidArgumentError` if ``frames`` holds something other
        than frame records, `NotFoundError` if a frame belongs to no target
        of the library, and `ConflictError` if a file changed since the token
        was given. Nothing is deleted then.
        """
        from astrometricslib.pipelines.shared.target_frames import delete_frames

        return delete_frames(self._catalog, frames, token=token)

    def exclude(self, frames: Sequence[FrameRecord], reason: str) -> Page[FrameRecord]:
        """Set frames aside by hand, so no stack uses them.

        Each file is moved into an ``_excluded`` folder beside it and is never
        deleted. The choice lasts until `restore` puts the frame back.

        Owner: astrometricslib.pipelines.stacking.frame_changes.exclude_frames

        Parameters
        ----------
        frames : `Sequence` [`FrameRecord`]
            Frames the target uses, as `query` gives them.
        reason : `str`
            Why, in your own words, such as ``"a satellite trail"``.

        Returns
        -------
        excluded : `Page` [`FrameRecord`]
            The excluded frames, each with an ``exclusion`` of the kind
            ``"by_hand"``. A frame whose file could not be moved is left out
            and stays in use.

        Notes
        -----
        Raises `InvalidArgumentError` if the reason is empty, and
        `NotFoundError` if a frame is not one its target uses. No frame is
        moved then.
        """
        from astrometricslib.pipelines.stacking.frame_changes import exclude_frames

        return exclude_frames(self._catalog, frames, reason)

    def restore(self, frames: Sequence[FrameRecord]) -> Page[FrameRecord]:
        """Put excluded frames back, whoever excluded them.

        The choice lasts: the next stack uses the frames even if they fail its
        check for clouds and trailed stars. A frame whose original place is
        taken, or that has no record of where it came from, stays where it is.

        Owner: astrometricslib.pipelines.stacking.frame_changes.restore_frames

        Parameters
        ----------
        frames : `Sequence` [`FrameRecord`]
            Excluded frames, as ``query(target, status="excluded")`` gives
            them.

        Returns
        -------
        restored : `Page` [`FrameRecord`]
            The target's records of the frames that went back.

        Notes
        -----
        Raises `NotFoundError` if a frame is not one of its target's excluded
        frames. No frame is moved then.
        """
        from astrometricslib.pipelines.stacking.frame_changes import restore_frames

        return restore_frames(self._catalog, frames)

    def get_statuses(self, target: Target) -> FrameStatusReport:
        """Say what state each frame of a target is in, for a status column.

        Each frame is ``included``, ``flagged`` (in the stack, but its stars
        are stretched: at least the warning level and kept by the
        the set-aside check, with a reason giving the numbers), ``not_stacked``
        (taken after the newest stack file was written, or there is no
        stack) or ``set_aside`` (moved into an `_excluded` folder, with the
        stacker's kind and reason). Nothing is written.

        Owner:
            astrometricslib.pipelines.stacking.frame_status.report_frame_statuses

        Parameters
        ----------
        target : `Target`
            The target.

        Returns
        -------
        report : `FrameStatusReport`
            ``frames`` (each with ``path``, ``name``, ``state``, ``kind``,
            ``reason``, ``date``, ``exposure_s``, ``elongation``,
            ``original_path``, ``restorable`` and ``restore_note``) and
            ``stacked_at``.
        """
        from astrometricslib.pipelines.stacking.frame_status import report_frame_statuses

        return report_frame_statuses(_check_target(target), self._catalog._config)
