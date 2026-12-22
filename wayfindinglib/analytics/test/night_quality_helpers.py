"""Purpose: Made-up science library data for the night review tests.

Description: Builds targets with light frames on several nights, the stored
frame measurements for them (good nights and one bad night), and a small
stand-in for the science library's ``targets`` and ``quality`` calls. The
night review tests in the Control tasks and in the facade share it.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from astropy.coordinates import SkyCoord

from astrometricslib import CaptureSetting, FrameRecord, Target
from astrometricslib._internal.frames import frame_subject_id
from astrometricslib._internal.quality import MeasurementOrigin, QualitySubject, StoredCaptureSetting
from astrometricslib.arguments import Page
from astrometricslib.models.target import FrameCapture
from astrometricslib.reports import MeasurementStatus, QualityMeasurement, SubjectLevel
from wayfindinglib.analytics.result_quality.efficiency import (
    PINNED_METRIC_VERSIONS,
    READ_NOISE_METRIC,
    SKY_NOISE_METRIC,
    SKY_RATE_METRIC,
    STAR_WIDTH_EFFECTIVE_ARCSEC_METRIC,
)

SETTING = CaptureSetting(
    camera="CamA",
    telescope="Scope",
    filter_name="L",
    exposure_s=60.0,
    gain=100,
    offset=10,
    binning=1,
)
FIRST_NIGHT = datetime(2026, 9, 24, 6, 0, tzinfo=UTC)
REVIEWED = (FIRST_NIGHT + timedelta(days=3)).date().isoformat()
STAR = ("HD 1", "09h 55m 33s", "+69° 03′ 55″")
OTHER = ("HD 2", "22h 37m 04s", "+34° 24′ 56″")


def make_target(spec: tuple[str, str, str], nights: int, frames_per_night: int = 4) -> Target:
    """Build a library target with light frames on several nights.

    Returns
    -------
    target : `Target`
        The target.
    """
    target_id, ra, dec = spec
    frames = []
    for night in range(nights):
        for index in range(frames_per_night):
            moment = FIRST_NIGHT + timedelta(days=night, minutes=2 * index)
            frames.append(
                FrameRecord(
                    path=f"/lib/lights/{target_id}/Scope/CamA/n{night}_{index:03d}.fits",
                    capture=FrameCapture(started_at=moment.timestamp(), exposure_s=60),
                )
            )
    return Target(id=target_id, sky=SkyCoord(ra, dec, unit=("hourangle", "deg")), frames=frames)


def make_row(
    metric: str,
    version: int,
    value: float,
    target: Target,
    frame: FrameRecord,
    action_taken: str | None = None,
) -> QualityMeasurement:
    """Build one stored frame row.

    Returns
    -------
    row : `QualityMeasurement`
        The row.
    """
    night = frame.capture.started_at.date().isoformat()
    return QualityMeasurement(
        metric=metric,
        definition_version=version,
        subject=QualitySubject(
            level=SubjectLevel.FRAME,
            subject_id=frame_subject_id(frame.path, target.id),
            target_id=target.id,
            observing_night_id=night,
            capture_setting_id=1,
        ),
        status=MeasurementStatus.MEASURED,
        value=value,
        origin=MeasurementOrigin.MEASURED,
        run_id="frames",
        measured_at=FIRST_NIGHT,
        action_taken=action_taken,
        row_id=abs(hash((metric, frame.path))) % 10_000_000,
    )


def make_rows(
    target: Target, bad_night: str, width: float = 3.0, elongation: float = 1.0
) -> list[QualityMeasurement]:
    """Build the frame rows of a target: good nights and one bad night.

    Parameters
    ----------
    target : `Target`
        The target.
    bad_night : `str`
        The night with the wide stars and bright sky.
    width : `float`, optional
        The star width on the bad night.
    elongation : `float`, optional
        The star elongation on the bad night.

    Returns
    -------
    rows : `list` [`QualityMeasurement`]
        Four metrics for each frame, and the elongation of the bad night.
    """
    rows = []
    for frame in target.frames:
        night = frame.capture.started_at.date().isoformat()
        bad = night == bad_night
        sky = 1.0 if bad else 0.5
        for metric, version, value in (
            (STAR_WIDTH_EFFECTIVE_ARCSEC_METRIC, 1, width if bad else 2.0),
            (SKY_RATE_METRIC, PINNED_METRIC_VERSIONS[SKY_RATE_METRIC], sky),
            (SKY_NOISE_METRIC, PINNED_METRIC_VERSIONS[SKY_NOISE_METRIC], (sky * 60.0) ** 0.5),
            (READ_NOISE_METRIC, PINNED_METRIC_VERSIONS[READ_NOISE_METRIC], 3.0),
        ):
            rows.append(make_row(metric, version, value, target, frame))
        if bad:
            rows.append(make_row("frame.star_elongation", 1, elongation, target, frame))
    return rows


class FakeLibrary:
    """A stand-in for the science library's ``targets`` and ``quality``."""

    def __init__(self, targets: list[Target], rows: list[QualityMeasurement]) -> None:
        """Keep the targets and the stored rows.

        Parameters
        ----------
        targets : `list` [`Target`]
            The library targets.
        rows : `list` [`QualityMeasurement`]
            Every stored measurement.
        """
        self.rows = rows
        self.targets = SimpleNamespace(
            query=lambda **_k: SimpleNamespace(items=tuple(targets)),
            get=lambda target_id, required=False: next(
                (target for target in targets if target.id == target_id), None
            ),
            frames=SimpleNamespace(query=lambda _target, **_filters: ()),
        )
        self.quality = SimpleNamespace(
            records=SimpleNamespace(
                query=self._query,
                get_calibration_identities=lambda target=None, **_k: [],
                get_capture_settings=lambda ids=None: [StoredCaptureSetting(id=1, setting=SETTING)],
            )
        )

    def _query(
        self,
        metric: str | None = None,
        level: str | None = None,
        target: Target | None = None,
        night: str | None = None,
        **_: Any,
    ) -> Page:
        """Answer ``quality.records.query`` from the stored rows.

        Returns
        -------
        answer : `Page`
            The rows that match.
        """
        return Page.of([
            row
            for row in self.rows
            if (metric is None or row.metric == metric)
            and (level is None or row.subject.level.value == level)
            and (target is None or row.subject.target_id == target.id)
            and (night is None or row.subject.observing_night_id == night)
        ])
