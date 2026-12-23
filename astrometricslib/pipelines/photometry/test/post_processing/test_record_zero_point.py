"""Tests that a run's zero points become the sensitivity of its frames.

The zero point is counted in ADU and the sensitivity in electrons. A frame
that was not measured, or whose camera gain is not known, must not get a
made-up value. The real `validate_output` is run too, to show that the
photometry run fills the frame records.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.pipelines.photometry import runner
from astrometricslib.pipelines.photometry.post_processing.record_zero_point import keep_sensitivities
from astrometricslib.pipelines.photometry.processing.catalog_zero_point import (
    CatalogBand,
    FrameZeroPoint,
    FrameZeroPointEstimate,
    SessionZeroPoints,
)
from astrometricslib.pipelines.pipeline_base import PipelineRequest


def _session_zero_points(band: CatalogBand, session_id: str) -> SessionZeroPoints:
    """Build one session of twelve frames with zero points.

    Parameters
    ----------
    band : `CatalogBand`
        The catalog band of the session.
    session_id : `str`
        The session's id.

    Returns
    -------
    session : `SessionZeroPoints`
        Twelve frames whose zero points wander a little around 21.5 mag,
        with a distinct path and exposure start each.
    """
    start = datetime(2026, 10, 3, 4, 0, 0)
    frames = tuple(
        FrameZeroPoint(
            frame_path=f"/library/lights/M 99/Apertura 75Q/M99_{session_id}_{index:03d}.fits",
            timestamp=start + timedelta(minutes=index),
            estimate=FrameZeroPointEstimate(
                zero_point_mag=21.5 + 0.01 * ((index % 5) - 2),
                error_mag=0.004,
                star_count=60,
                reason="",
                color_slope=0.08 if band is CatalogBand.SIMBAD_V else None,
                color_reason="" if band is CatalogBand.SIMBAD_V else "color term not fitted: no color",
                star_sample_error_mag=0.02,
            ),
        )
        for index in range(12)
    )
    return SessionZeroPoints(session_id, band, "", frames, star_set_size=80)


def test_the_frame_record_gets_the_sensitivity_counted_in_electrons() -> None:
    """The zero point is in ADU; the gain turns it into electrons."""
    session = replace(_session_zero_points(CatalogBand.GAIA_G, "night-1"), gain_e_per_adu=0.25)
    path, zero_point = session.frames[0].frame_path, session.frames[0].estimate.zero_point_mag
    assert path is not None and zero_point is not None
    measured, other = FrameRecord(path=path), FrameRecord(path="/not/measured.fits")
    other.quality.sensitivity_mag = 20.0

    keep_sensitivities([session], [measured, other])

    assert measured.quality.sensitivity_mag == pytest.approx(zero_point - 1.50515, abs=1e-5)
    assert other.quality.sensitivity_mag == pytest.approx(20.0)

    # Without the gain it cannot be said in electrons. A session in V has no
    # row, so it changes nothing.
    keep_sensitivities([_session_zero_points(CatalogBand.SIMBAD_V, "night-1")], [measured])
    assert measured.quality.sensitivity_mag is not None
    keep_sensitivities([replace(session, gain_e_per_adu=None)], [measured])
    assert measured.quality.sensitivity_mag is None


def test_a_photometry_run_fills_in_the_sensitivity_of_its_frames() -> None:
    """validate_output puts the values on the records of the target."""
    session = replace(_session_zero_points(CatalogBand.GAIA_G, "night-1"), gain_e_per_adu=1.0)
    path = session.frames[0].frame_path
    assert path is not None
    target = Target(id="M 99", frames=[FrameRecord(path=path)])
    result = runner._empty_photometry_result("no frames for the requested filter")
    result.payload["all_session_zero_points"] = [session]
    options = {"job_id": "job-9", "measured_at": datetime(2026, 10, 23, 12, 0, tzinfo=UTC)}

    runner.PhotometryPipelineAdapter().validate_output(
        PipelineRequest(target=target, catalog_access=None, options=options), result
    )

    assert target.frames[0].quality.sensitivity_mag == pytest.approx(
        session.frames[0].estimate.zero_point_mag
    )
