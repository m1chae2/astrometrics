"""Purpose: Stand-ins for the tests of observations and their frames.

Description: Builds frame records, frame-level quality rows and a small fake
science library, so the tests of frame sharing, observations, schedules and
suggestions run with no real data. The fake keeps its
frames in memory and never touches a file or a database.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from astrometricslib import FilterType, FrameRecord, Target
from astrometricslib._internal.frames import frame_subject_id
from astrometricslib._internal.quality import MeasurementOrigin, QualitySubject
from astrometricslib.arguments import Page
from astrometricslib.exceptions import NotFoundError
from astrometricslib.models.target import FrameCapture, FrameExclusion
from astrometricslib.reports import (
    LimitTier,
    MeasurementStatus,
    QualityLimit,
    QualityMeasurement,
    SubjectLevel,
)
from wayfindinglib.test.camera_profile_support import NO_CAMERAS
from wayfindinglib.test.observatory_support import equipment_of

NIGHT_START = datetime(2026, 10, 24, 22, 0, tzinfo=UTC)
"""A time during the night of 2026-10-24, used as frame time zero."""

SETUP = "Test Scope"
"""The configuration id that `make_frame` gives a frame. It is the default
equipment of `FakeLibrary`."""


def make_frame(
    index: int,
    *,
    target_id: str = "M 81",
    filter_value: FilterType | str = FilterType.L,
    exposure_s: float = 60.0,
    gain: int = 120,
    offset: int = 10,
    binning: int | None = 1,
    camera: str = "Test Camera",
    telescope: str = "Test Scope",
    taken: datetime | None = None,
    excluded: bool = False,
) -> FrameRecord:
    """Build one frame record.

    Parameters
    ----------
    index : `int`
        The frame's number. Sets its file name and, when `taken` is not
        given, its time (one minute after `NIGHT_START` for each number).
    target_id : `str`, optional
        The target folder name.
    filter_value : `FilterType` or `str`, optional
        The frame's filter.
    exposure_s : `float`, optional
        The exposure in seconds.
    gain : `int`, optional
        The gain setting.
    offset : `int`, optional
        The offset.
    binning : `int` or `None`, optional
        The binning factor.
    camera : `str`, optional
        The camera's name in the record.
    telescope : `str`, optional
        The telescope of the frame's configuration, which has the same id.
    taken : `datetime`, optional
        When the frame was taken.
    excluded : `bool`, optional
        Whether the frame was set aside.

    Returns
    -------
    frame : `FrameRecord`
        The frame.
    """
    when = taken or NIGHT_START + timedelta(minutes=index)
    parts = [
        "/data",
        "lights",
        target_id,
        telescope,
        camera,
        *(["_excluded"] if excluded else []),
        f"f{index:04d}.fits",
    ]
    return FrameRecord(
        path="/".join(parts),
        configuration_id=telescope,
        capture=FrameCapture(
            filter=filter_value,
            gain=gain,
            offset=offset,
            exposure_s=exposure_s,
            started_at=when.timestamp(),
            camera=camera,
            binning=binning,
        ),
        exclusion=FrameExclusion(kind="clouded", reason="Clouds.") if excluded else None,
    )


def judgment_row(
    frame: FrameRecord, target_id: str = "M 81", *, failed: bool = False, row_id: int = 1
) -> QualityMeasurement:
    """Build a frame-level quality row for one frame.

    Parameters
    ----------
    frame : `FrameRecord`
        The frame the row is about.
    target_id : `str`, optional
        The target.
    failed : `bool`, optional
        Whether the row's self-check failed (the frame is flagged).
    row_id : `int`, optional
        The row id.

    Returns
    -------
    row : `QualityMeasurement`
        The row.
    """
    return QualityMeasurement(
        metric="frame.set_aside_sky_median_adu",
        definition_version=1,
        subject=QualitySubject(
            level=SubjectLevel.FRAME,
            subject_id=frame_subject_id(frame.path, target_id),
            target_id=target_id,
        ),
        status=MeasurementStatus.MEASURED,
        value=0.9,
        check_outcome="failed" if failed else "passed",
        check_limit=QualityLimit(
            value=0.8, unit="", tier=LimitTier.DESIGN_ESTIMATE, derivation="a test limit"
        ),
        origin=MeasurementOrigin.MEASURED,
        run_id="run",
        measured_at=NIGHT_START,
        row_id=row_id,
    )


class FakeLibrary:
    """A science library stand-in that holds frames and quality rows in memory.

    Parameters
    ----------
    frames_by_target : `dict` [`str`, `list` [`FrameRecord`]]
        The frames of each target.
    rows : `list` [`QualityMeasurement`], optional
        Every stored row. `quality.records.query` filters them.
    object_types : `dict` [`str`, `str`], optional
        The stored SIMBAD object type of each target. A target left out has
        none.
    """

    def __init__(
        self,
        frames_by_target: dict[str, list[FrameRecord]],
        rows: list[QualityMeasurement] | None = None,
        object_types: dict[str, str] | None = None,
    ) -> None:
        self.frames_by_target = frames_by_target
        self.rows = rows or []
        self.object_types = object_types or {}
        self.read_failures: set[str] = set()
        self.targets = SimpleNamespace(
            get=self._get_target,
            query=lambda **_k: SimpleNamespace(items=tuple(self._list_targets())),
            frames=SimpleNamespace(query=self._query_frames),
            get_record_versions=self._record_versions,
        )
        self.config = NO_CAMERAS
        self.equipment = equipment_of(SETUP, "scope1", "Other Scope", "t1")
        by_id = {item.id: item for item in self.equipment.query()}
        self.equipment.get = by_id.get
        self.equipment.get_default = lambda: by_id[SETUP]
        self.quality = SimpleNamespace(records=SimpleNamespace(query=self._query))

    def _record_versions(self) -> SimpleNamespace:
        """Give a text for each target that changes with what is held of it.

        Returns
        -------
        versions : `types.SimpleNamespace`
            ``versions``: by id, as ``targets.get_record_versions`` answers.
        """
        unowned = [row for row in self.rows if row.subject.target_id is None]
        versions = {
            name: repr((
                [frame.model_dump_json() for frame in frames],
                [row.model_dump_json() for row in self.rows if row.subject.target_id == name],
                [row.model_dump_json() for row in unowned],
            ))
            for name, frames in self.frames_by_target.items()
        }
        return SimpleNamespace(versions=versions)

    def _get_target(
        self, target_id: str | Target, refresh: bool | str = False, *, required: bool = False
    ) -> Target | None:
        """Give a target holding the frames, or `None` for an unknown id.

        Parameters
        ----------
        target_id : `str` or `Target`
            The target. A `Target` is given back as it is, as the library does.
        refresh : `bool` or `str`, optional
            Ignored.
        required : `bool`, optional
            Raise `NotFoundError` instead of giving `None`.

        Returns
        -------
        target : `Target` or `None`
            The target.

        Raises
        ------
        OSError
            For a target listed in `read_failures`.
        NotFoundError
            For an unknown id when ``required`` is set.
        """
        if isinstance(target_id, Target):
            return target_id
        if target_id in self.read_failures:
            raise OSError("disk unreadable")
        if target_id not in self.frames_by_target:
            if required:
                raise NotFoundError(f"No target with id {target_id!r} in the library.")
            return None
        return Target(
            id=target_id,
            frames=[frame for frame in self.frames_by_target[target_id] if frame.exclusion is None],
            catalog={"object_type": self.object_types.get(target_id)},
        )

    def _query_frames(self, target: Target, *, status: str = "included", **_filters: Any) -> Page:
        """List a target's frames, or the ones set aside.

        Returns
        -------
        frames : `Page` [`FrameRecord`]
            The frames.
        """
        return Page.of([
            frame
            for frame in self.frames_by_target.get(target.id, [])
            if (frame.exclusion is None) == (status == "included")
        ])

    def _list_targets(self) -> list[Target]:
        """Give every target.

        Returns
        -------
        targets : `list` [`Target`]
            The targets.
        """
        return [Target(id=target_id) for target_id in self.frames_by_target]

    def _query(self, **arguments: Any) -> Page:
        """Filter the stored rows the way `quality.records.query` does.

        Parameters
        ----------
        **arguments : `Any`
            The `quality.records.query` arguments. Only `metric`, `level` and
            `target` are used.

        Returns
        -------
        answer : `Page`
            The matching rows.
        """
        return Page.of([
            row
            for row in self.rows
            if (arguments.get("metric") is None or row.metric == arguments["metric"])
            and (arguments.get("level") is None or row.subject.level.value == arguments["level"])
            and (arguments.get("target") is None or row.subject.target_id == arguments["target"].id)
        ])
