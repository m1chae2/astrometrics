"""Purpose: Fakes of the science library's stored frame measurements.

Description: The capture history and the performance envelope read each
frame's star width, shape and saturation from the stored quality
measurements (`astrometrics.quality.records.query`). These helpers stand in
for that read with made-up rows, so tests state only which values a frame
has.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from astrometricslib._internal.frames import frame_subject_id
from astrometricslib.arguments import Page
from astrometricslib.models.quality.measurement import MeasurementOrigin, QualitySubject, SubjectLevel
from astrometricslib.reports import MeasurementStatus, QualityMeasurement
from wayfindinglib.test.camera_profile_support import (
    NO_CAMERAS,
    camera_profile_calibration,
    no_camera_profiles_calibration,
)
from wayfindinglib.test.observatory_support import observatories_of


def stored_measurement(
    metric: str,
    subject_id: str,
    value: float | None,
    row_id: int,
    definition_version: int = 1,
    channel: str | None = None,
) -> QualityMeasurement:
    """Build one stored frame measurement.

    Returns
    -------
    measurement : `QualityMeasurement`
        A measured row, or a not-measured row when `value` is `None`.
    """
    return QualityMeasurement(
        metric=metric,
        definition_version=definition_version,
        subject=QualitySubject(level=SubjectLevel.FRAME, subject_id=subject_id, channel=channel),
        status=MeasurementStatus.MEASURED if value is not None else MeasurementStatus.NOT_MEASURED,
        value=value,
        reason="" if value is not None else "no stars found",
        origin=MeasurementOrigin.MEASURED,
        run_id="test-run",
        measured_at=datetime(2026, 9, 24, tzinfo=UTC),
        row_id=row_id,
    )


class FakeAstrometrics:
    """A science-library stand-in: one target, its frames, their stored rows.

    Parameters
    ----------
    frames : `list`
        Frame records (anything with the attributes a capture frame reads).
    values_by_path : `dict`, optional
        For a frame path, its stored values by metric name. A frame not listed
        has no stored rows.
    target_id : `str`, optional
        The target's id.
    camera_config : `AppConfiguration`, optional
        The configuration that holds the camera profiles. Without it the
        stand-in knows no camera profiles.
    """

    def __init__(
        self,
        frames: list[Any],
        values_by_path: dict[str, dict[str, float | None]] | None = None,
        target_id: str = "Target",
        camera_config: Any = None,
    ) -> None:
        """Keep the frames and build the stored rows."""
        self.rows: list[QualityMeasurement] = []
        row_id = 1
        for path, values in (values_by_path or {}).items():
            for metric, value in values.items():
                self.rows.append(stored_measurement(metric, frame_subject_id(path, target_id), value, row_id))
                row_id += 1
        target = SimpleNamespace(
            id=target_id,
            frames=frames,
            _frame_subject_id=lambda frame: frame_subject_id(frame.path, target_id),
        )
        self.targets = SimpleNamespace(query=lambda **_k: SimpleNamespace(items=(target,)))
        self.quality = SimpleNamespace(
            records=SimpleNamespace(query=self._query, get_data_version=self._data_version)
        )
        self.calibration = (
            camera_profile_calibration(camera_config)
            if camera_config is not None
            else no_camera_profiles_calibration()
        )
        self.config = camera_config if camera_config is not None else NO_CAMERAS
        # A frame's configuration has the id of its telescope's name here.
        self.observatories = observatories_of(*{frame.configuration_id for frame in frames})

    def _query(self, metric: str | None = None, level: str | None = None, **_: Any) -> Page:
        """Answer `astrometrics.quality.records.query` from the made-up rows.

        Returns
        -------
        answer : `Page`
            The rows of the asked metric (all rows when none is asked).
        """
        return Page.of([row for row in self.rows if metric is None or row.metric == metric])

    def _data_version(self, metric: str | None = None, **_: Any) -> str:
        """Answer `astrometrics.quality.records.get_data_version`.

        Returns
        -------
        version : `str`
            A text made from the made-up rows of the asked metric, so it
            changes exactly when they do.
        """
        return repr([(row.row_id, row.value) for row in self.rows if metric is None or row.metric == metric])
