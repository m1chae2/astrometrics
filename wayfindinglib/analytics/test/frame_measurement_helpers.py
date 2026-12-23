"""Purpose: Fakes of the science library's stored star widths.

Description: The capture history and the performance envelope read the star
width of each frame from the stored measurements. These helpers stand in for
that read with made-up rows, so tests state only which width a frame has.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from astrometricslib._internal.frames import frame_subject_id
from astrometricslib.arguments import Page
from astrometricslib.models.quality.measurement import MeasurementOrigin, QualitySubject, SubjectLevel
from astrometricslib.reports import MeasurementStatus, QualityMeasurement
from wayfindinglib.analytics.star_definitions import PRESENT_STAR_DEFINITION, STAR_WIDTH_ARCSEC_METRIC
from wayfindinglib.test.camera_profile_support import (
    NO_CAMERAS,
)
from wayfindinglib.test.observatory_support import equipment_of


def stored_width(subject_id: str, width_arcsec: float | None) -> QualityMeasurement:
    """Build one stored star width.

    Returns
    -------
    measurement : `QualityMeasurement`
        A measured row, or a not-measured row when the width is `None`.
    """
    return QualityMeasurement(
        metric=STAR_WIDTH_ARCSEC_METRIC,
        definition_version=PRESENT_STAR_DEFINITION,
        subject=QualitySubject(level=SubjectLevel.FRAME, subject_id=subject_id),
        status=MeasurementStatus.NOT_MEASURED if width_arcsec is None else MeasurementStatus.MEASURED,
        value=width_arcsec,
        reason="no stars found" if width_arcsec is None else "",
        origin=MeasurementOrigin.MEASURED,
        run_id="test-run",
        measured_at=datetime(2026, 9, 24, tzinfo=UTC),
    )


class FakeAstrometrics:
    """A science-library stand-in: one target, its frames, their star widths.

    Parameters
    ----------
    frames : `list`
        Frame records (anything with the attributes a capture frame reads).
    widths_by_path : `dict`, optional
        The star width of each frame, in arcseconds, by its path. A frame not
        listed has no stored row.
    target_id : `str`, optional
        The target's id.
    camera_config : `AppConfiguration`, optional
        The configuration that holds the camera profiles. Without it the
        stand-in knows no camera profiles.
    """

    def __init__(
        self,
        frames: list[Any],
        widths_by_path: dict[str, float | None] | None = None,
        target_id: str = "Target",
        camera_config: Any = None,
    ) -> None:
        """Keep the frames and build the stored rows."""
        self.rows = [
            stored_width(frame_subject_id(path, target_id), width)
            for path, width in (widths_by_path or {}).items()
        ]
        target = SimpleNamespace(
            id=target_id,
            frames=frames,
            _frame_subject_id=lambda frame: frame_subject_id(frame.path, target_id),
        )
        self.targets = SimpleNamespace(query=lambda **_k: SimpleNamespace(items=(target,)))
        self.quality = SimpleNamespace(
            records=SimpleNamespace(
                query=lambda *, metric, level: Page.of([row for row in self.rows if row.metric == metric])
            )
        )
        self.config = camera_config if camera_config is not None else NO_CAMERAS
        # A frame's configuration has the id of its telescope's name here.
        self.equipment = equipment_of(*{frame.configuration_id for frame in frames})
