"""Tests for the one-time fill of the frames' sky glow and sensitivity.

A small library holds frames and their stored measurements. The tests check
that a count changes nothing, that a fill makes a backup first and turns the
stored zero point into electrons, and that a frame with a value keeps it.
"""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib import AppConfiguration, Astrometrics
from astrometricslib._internal.drivers.local_database import save_target
from astrometricslib._internal.drivers.quality_store import QualityStore
from astrometricslib.models.quality.measurement import (
    MeasurementOrigin,
    MeasurementStatus,
    QualityMeasurement,
    QualitySubject,
    SubjectLevel,
)
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.scripts import fill_frame_quality as script
from astrometricslib.utilities.frame_identity import frame_subject_id

SKY = script.FRAME_SKY_RATE_E_PER_S_PER_PX
ZERO_POINT = script.PHOTOMETRY_CATALOG_ZERO_POINT_GAIA_G_MAG
FRAMES = ("/lights/M 99/color.fits", "/lights/M 99/known.fits", "/lights/M 99/old.fits")


def _row(path: str, metric: str, value: float, version: int, channel: str | None = None) -> QualityMeasurement:
    """Build a stored row of one frame.

    Returns
    -------
    row : `QualityMeasurement`
        The row.
    """
    return QualityMeasurement(
        metric=metric,
        definition_version=version,
        subject=QualitySubject(
            level=SubjectLevel.FRAME,
            subject_id=frame_subject_id(path, "M 99"),
            target_id="M 99",
            channel=channel,
        ),
        status=MeasurementStatus.MEASURED,
        value=value,
        origin=MeasurementOrigin.MEASURED,
        run_id="run",
        measured_at=datetime(2026, 12, 1, tzinfo=UTC),
    )


@pytest.fixture
def config(config_in_tmp_path: AppConfiguration, monkeypatch: pytest.MonkeyPatch) -> AppConfiguration:
    """Build a library with three frames and their stored rows.

    Returns
    -------
    config : `AppConfiguration`
        Its settings. The camera has a gain of 0.25 electrons per ADU.
    """
    config = config_in_tmp_path
    frames = [FrameRecord(path=path) for path in FRAMES]
    frames[1].quality.sky_glow = 9.0
    save_target(config, Target(id="M 99", frames=frames))
    QualityStore.from_configuration(config).write_measurements([
        *(_row(FRAMES[0], SKY, value, 3, color) for value, color in ((1.0, "R"), (2.0, "G"), (6.0, "B"))),
        _row(FRAMES[0], ZERO_POINT, 22.0, 1),
        _row(FRAMES[1], SKY, 4.0, 3),
        _row(FRAMES[2], SKY, 5.0, 1),
    ])
    noise = SimpleNamespace(gain_e_per_adu=SimpleNamespace(value=0.25))
    profile = SimpleNamespace(sensor_noise_for=lambda *_setting, **_options: noise)
    monkeypatch.setattr(script, "resolve_camera_profile", lambda _camera: profile)
    monkeypatch.setattr(script, "get_configuration", lambda: config)
    monkeypatch.setattr(script, "configure_logging", lambda *_arguments, **_options: None)
    return config


def _values(config: AppConfiguration) -> list[tuple[float | None, float | None]]:
    """Read the two values of each stored frame.

    Returns
    -------
    values : `list` [`tuple`]
        The sky glow and the sensitivity of each frame.
    """
    frames = Astrometrics(config).targets.get("M 99").frames
    return [(frame.quality.sky_glow, frame.quality.sensitivity_mag) for frame in frames]


def test_counting_changes_nothing(config: AppConfiguration, capsys: pytest.CaptureFixture[str]) -> None:
    """Without --apply the counts are shown and the frames stay."""
    assert script.main([]) == 0
    text = capsys.readouterr().out
    assert "Frames: 3" in text
    assert "would get a sky glow: 1" in text
    assert "would get a sensitivity: 1" in text
    assert "Nothing was changed" in text
    assert _values(config) == [(None, None), (9.0, None), (None, None)]


def test_the_fill_backs_up_first_and_counts_the_sensitivity_in_electrons(
    config: AppConfiguration, tmp_path: Path
) -> None:
    """A row of an older definition is not used, and a value is kept."""
    assert script.main(["--apply", "--backup-root", str(tmp_path / "backup")]) == 0

    first, known, old = _values(config)
    # The middle color, and 22 + 2.5 log10(0.25).
    assert first == pytest.approx((2.0, 20.4949), abs=1e-4)
    assert known == (9.0, None)
    assert old == (None, None)
    assert len(list((tmp_path / "backup").glob("frame-quality_*/astrometrics.db"))) == 1


def test_a_frame_with_no_known_gain_gets_no_sensitivity(
    config: AppConfiguration, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without the gain the camera counts cannot be turned into electrons."""
    profile = SimpleNamespace(sensor_noise_for=lambda *_setting, **_options: None)
    monkeypatch.setattr(script, "resolve_camera_profile", lambda _camera: profile)
    assert script.main([]) == 0
    assert "gain is not known: 1" in capsys.readouterr().out
