"""Purpose: Unit tests for `Observatory` and its six children.

Description: Verifies equipment activation round-trips, that the
correction methods use the saved calibration (and refuse when none
exists for the active pairing), that the safety monitor's hysteresis is
kept across calls through the same `observatory`, that safe-state and
capability promotion work end to end, that the hardware commands reach
the simulator, and that the non-hardware methods never import the INDI
driver layer.
"""

import os
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from pytest_mock import MockerFixture

from astrometricslib import AppConfiguration, SkyPosition
from astrometricslib.exceptions import (
    ConfigurationError,
    ConflictError,
    InvalidArgumentError,
    PermissionDeniedError,
)
from wayfindinglib.api.observatory import Observatory, equipment, guiding, mount, safety
from wayfindinglib.api.observatory.internal_calls import InternalCalls
from wayfindinglib.api.review import ObservationReview
from wayfindinglib.drivers.butler import DiskButler
from wayfindinglib.drivers.interfaces.guiding_driver import GuidingDriver, GuidingReading
from wayfindinglib.models.equipment_and_site.enclosure import Enclosure, EnclosureType
from wayfindinglib.models.equipment_and_site.focus_model import FocusModel
from wayfindinglib.models.equipment_and_site.guider_calibration import GuiderCalibration
from wayfindinglib.models.policy.delegation import DelegationPolicy, DelegationState, ObservatoryCapability
from wayfindinglib.models.policy.safety import SafetyRule, SafetyRuleSet, SafetyVerdict
from wayfindinglib.tasks.control_tasks import ekos_log_ingestion, external_alignment, night_analysis
from wayfindinglib.tasks.control_tasks.safe_state import SafeStateSteps

_NOW = datetime(2026, 8, 5, 4, 0, 0, tzinfo=UTC)


def _policy(observatory: Observatory) -> DelegationPolicy:
    """Read the saved delegation policy.

    Returns
    -------
    policy : `DelegationPolicy`
        The saved policy.
    """
    return observatory.get_status(parts=["safety"]).safety.delegation_policy


@pytest.fixture
def utc_host_timezone() -> Iterator[None]:
    """Pin the process's local time zone to UTC for the test, then restore it.

    PHD2/Ekos guide logs carry no time zone, so
    `wayfindinglib.drivers.phd2.guide_log_parser._parse_timestamp` reads
    them as local time on whatever machine is doing the parsing -- correct
    for a real observatory, but it means a test built around the guide
    log's and the analyze log's (which *does* carry an explicit zone)
    timestamps agreeing with each other would otherwise only pass on a
    machine whose local zone happens to match the fixture data's author,
    not in CI or for a contributor elsewhere.
    """
    if not hasattr(time, "tzset"):
        pytest.skip("Windows cannot change the time zone of a running program (no time.tzset)")
    original_tz = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    try:
        yield
    finally:
        if original_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original_tz
        time.tzset()


@pytest.fixture
def app_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppConfiguration:
    """Build a real, isolated AppConfiguration and matching DiskButler.

    Returns
    -------
    config : `AppConfiguration`
        A fresh, isolated configuration instance.
    """
    from astrometricslib import AppConfiguration

    config_path = tmp_path / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(tmp_path / "wayfinding_library")}})
    return config


@pytest.fixture
def observatory(app_config: AppConfiguration) -> Observatory:
    """Build an Observatory backed by the isolated app_config/butler.

    Returns
    -------
    observatory : `Observatory`
        The constructed astrometrics.
    """
    butler = DiskButler(app_config=app_config)
    return Observatory(config=app_config, butler=butler)


def _configure_active_rig(app_config: AppConfiguration) -> None:
    """Make one telescope and one camera the active rig."""
    app_config.update_config({
        "Observatory.Telescope": {"models": "Rig A", "active_telescope": "Rig A"},
        "Observatory.Telescope.Rig A": {"focal_length_mm": "450.0", "focal_ratio": "6.0"},
        "Observatory.Camera": {"models": "CamA", "default_primary_camera": "CamA"},
        "Observatory.Camera.CamA": {
            "pixel_size_μm": "3.76",
            "sensor_width_px": "6248",
            "sensor_height_px": "4176",
        },
    })


def test_the_default_configuration_is_the_equipment_in_use(
    observatory: Observatory, app_config: AppConfiguration, tmp_path: Path
) -> None:
    """Choosing another default switches the telescope and its settings."""
    _configure_active_rig(app_config)
    app_config.update_config({
        "Image Library": {"path": str(tmp_path / "library")},
        "Observatory.Telescope": {"models": "Rig A, Rig B"},
        "Observatory.Telescope.Rig B": {"focal_length_mm": "135.0"},
    })
    (tmp_path / "library").mkdir()
    configurations = observatory._context.astrometrics.equipment
    active = configurations.get_default()
    assert active is not None and active.id and active.telescope.id == "Rig A" and active.camera.id == "CamA"
    from astrometricslib import Telescope

    rig_b = configurations.create(
        active.model_copy(
            update={
                "id": "",
                "name": "",
                "telescope": Telescope(id="Rig B", name="Rig B", focal_length_mm=135.0),
            }
        )
    )
    configurations.set_default(rig_b)
    assert configurations.get_default() == rig_b
    assert observatory.get_status(parts=["equipment"]).equipment.telescope.id == "Rig B"
    settings = observatory.equipment.get_settings()
    assert settings.configuration_id == rig_b.id
    updated = observatory.equipment.update_settings(settings, min_altitude_deg=25.0)
    assert updated.min_altitude_deg == pytest.approx(25.0)
    # The safety check of the mount reads the telescope in use.
    assert observatory._context.active_telescope().min_altitude_deg == pytest.approx(25.0)
    # The other set of equipment keeps its own limits.
    assert observatory.equipment.get_settings(active).min_altitude_deg == pytest.approx(0.0)


def test_guider_plate_scale_falls_back_to_main_telescope_with_no_active_rig(
    observatory: Observatory,
) -> None:
    """Verify guider_plate_scale_arcsec_per_px() is None with no active rig."""
    assert observatory._context.guider_plate_scale_arcsec_per_px() is None


def test_guider_plate_scale_uses_main_telescope_with_no_guide_scope_configured(
    observatory: Observatory, app_config: AppConfiguration
) -> None:
    """Verify the guide-aware plate scale matches the main one, by default."""
    _configure_active_rig(app_config)

    assert observatory.get_status(parts=["equipment"]).equipment.guide_scope is None
    plate_scale = observatory._context.guider_plate_scale_arcsec_per_px()
    expected = 206.265 * 3.76 / 450.0
    assert plate_scale == pytest.approx(expected, abs=1e-4)


def test_guider_plate_scale_uses_active_guide_scope_focal_length(
    observatory: Observatory, app_config: AppConfiguration
) -> None:
    """Verify an active guide scope's focal length replaces the telescope's."""
    _configure_active_rig(app_config)
    app_config.update_config({
        "Observatory.GuideScope": {"models": "Orion 50mm", "active_guide_scope": "Orion 50mm"},
        "Observatory.GuideScope.Orion 50mm": {"focal_length_mm": "162.0"},
    })

    assert observatory.get_status(parts=["equipment"]).equipment.guide_scope.id == "Orion 50mm"
    plate_scale = observatory._context.guider_plate_scale_arcsec_per_px()
    main_plate_scale = 206.265 * 3.76 / 450.0
    guide_plate_scale = 206.265 * 3.76 / 162.0
    assert plate_scale == pytest.approx(guide_plate_scale, abs=1e-4)
    assert plate_scale != pytest.approx(main_plate_scale, abs=1e-4)


def test_guider_plate_scale_uses_the_active_guide_camera_pixel_size(
    observatory: Observatory, app_config: AppConfiguration
) -> None:
    """Verify a guide camera's pixel size is used, not the main one's."""
    _configure_active_rig(app_config)
    app_config.update_config({
        "Observatory.GuideScope": {"models": "Orion 50mm", "active_guide_scope": "Orion 50mm"},
        "Observatory.GuideScope.Orion 50mm": {"focal_length_mm": "162.0"},
        "Observatory.Camera": {"models": "CamA, GuideCam", "default_guide_camera": "GuideCam"},
        "Observatory.Camera.GuideCam": {
            "pixel_size_μm": "3.75",
            "sensor_width_px": "1280",
            "sensor_height_px": "960",
        },
    })

    assert observatory.get_status(parts=["equipment"]).equipment.guide_camera.id == "GuideCam"
    assert observatory._context.guider_plate_scale_arcsec_per_px() == pytest.approx(
        206.265 * 3.75 / 162.0, abs=1e-4
    )


_EKOS_GUIDE_LOG = (
    # Guide logs carry no time zone (see utc_host_timezone's docstring), so
    # these clock times are written as the true-UTC equivalent of the
    # analyze log's "2026-09-23 20:31:48.442 MDT" -- i.e. already shifted
    # +6h and a day later -- so they land inside its overlap window once
    # the test pins the host's local zone to UTC.
    "KStars version 3.8.3. PHD2 log version 2.5. Log enabled at 2026-09-24 02:43:05\n\n"
    "Guiding Begins at 2026-09-24 02:50:00\n"
    "Pixel scale = 6.39 arc-sec/px, Binning = 1, Focal length = 121.05 mm\n"
    "Frame,Time,mount,dx,dy,RARawDistance,DECRawDistance,RAGuideDistance,DECGuideDistance,"
    "RADuration,RADirection,DECDuration,DECDirection,XStep,YStep,StarMass,SNR,ErrorCode\n"
    '1,2.0,"Mount",0.1,0.1,0.100,0.200,0.1,0.1,10,E,10,N,,,250000,40.0,0\n'
    "Guiding Ends at 2026-09-24 02:55:00\n"
)
_EKOS_ANALYZE_LOG = (
    "#KStars version 3.8.3. Analyze log version 1.0.\n\n"
    "AnalyzeStartTime,2026-09-23 20:31:48.442,MDT\n"
    "CaptureComplete,1500.0,30.000,Luminance,1.262,/home/stellarmate/M_27_001.fits,238,460,0.452\n"
)


def test_ingest_ekos_session_logs_stores_samples_and_a_retrievable_session(
    observatory: Observatory,
    app_config: AppConfiguration,
    tmp_path: Path,
    utc_host_timezone: None,
) -> None:
    """Verify the whole chain with a real Butler and a real log database."""
    (tmp_path / "science_library").mkdir()
    app_config.update_config({"Image Library": {"path": str(tmp_path / "science_library")}})
    logs_directory = tmp_path / "ekos_logs"
    logs_directory.mkdir()
    (logs_directory / "guide_log-2026-09-23T20-43-05.txt").write_text(_EKOS_GUIDE_LOG, encoding="utf-8")
    (logs_directory / "ekos-2026-09-23T20-31-48.analyze").write_text(_EKOS_ANALYZE_LOG, encoding="utf-8")

    summary = ekos_log_ingestion.ingest_ekos_logs(observatory._context, str(logs_directory), download=False)

    assert summary["guide_samples_stored"] == 1
    assert summary["session_contexts_stored"] == 1
    assert summary["nights"] == ["2026-09-23"]
    (listed,) = ObservationReview(observatory).nights.query_ekos_sessions()
    assert listed.id == "2026-09-23T20-31-48"
    assert listed.captures == 1
    assert "guide_focal_mm=121" in listed.equipment_fingerprint
    context = night_analysis.ekos_session_record(observatory._context, "2026-09-23T20-31-48")
    assert context.equipment.guide_pixel_scale_arcsec_per_px == pytest.approx(6.39)
    (run,) = night_analysis.guiding_runs(observatory._context)
    assert run.session_id == "2026-09-23"
    assert night_analysis.guiding_runs(observatory._context, "1999-01-01") == []


def test_ingest_ekos_session_logs_twice_does_not_duplicate_anything(
    observatory: Observatory,
    app_config: AppConfiguration,
    tmp_path: Path,
    utc_host_timezone: None,
) -> None:
    """Verify a repeat run leaves one sample and one session record."""
    (tmp_path / "science_library").mkdir()
    app_config.update_config({"Image Library": {"path": str(tmp_path / "science_library")}})
    logs_directory = tmp_path / "ekos_logs"
    logs_directory.mkdir()
    (logs_directory / "guide_log-2026-09-23T20-43-05.txt").write_text(_EKOS_GUIDE_LOG, encoding="utf-8")
    (logs_directory / "ekos-2026-09-23T20-31-48.analyze").write_text(_EKOS_ANALYZE_LOG, encoding="utf-8")

    ekos_log_ingestion.ingest_ekos_logs(observatory._context, str(logs_directory), download=False)
    ekos_log_ingestion.ingest_ekos_logs(observatory._context, str(logs_directory), download=False)

    assert len(ObservationReview(observatory).nights.query_ekos_sessions()) == 1
    assert len(observatory._context.records.get_guiding_samples()) == 1


def test_get_ekos_session_context_is_none_for_an_unknown_session(observatory: Observatory) -> None:
    """Verify asking for a session that was never recorded gives None."""
    assert night_analysis.ekos_session_record(observatory._context, "1999-01-01T00-00-00") is None


def _configure_two_rigs(app_config: AppConfiguration) -> None:
    """Configure two complete equipment setups, a short and a long one."""
    app_config.update_config({
        "Observatory.Telescope": {"models": "Short, Long", "active_telescope": "Short"},
        "Observatory.Telescope.Short": {"focal_length_mm": "400.0", "focal_ratio": "5.0"},
        "Observatory.Telescope.Long": {"focal_length_mm": "1000.0", "focal_ratio": "8.0"},
        "Observatory.GuideScope": {"models": "Guide 120, Guide 240", "active_guide_scope": "Guide 120"},
        "Observatory.GuideScope.Guide 120": {"focal_length_mm": "120.0", "aperture_mm": "30"},
        "Observatory.GuideScope.Guide 240": {"focal_length_mm": "240.0", "aperture_mm": "50"},
        "Observatory.Camera": {
            "models": "Main A, Main B, Guider",
            "default_primary_camera": "Main A",
            "default_guide_camera": "Guider",
        },
        "Observatory.Camera.Main A": {
            "pixel_size_μm": "3.76",
            "sensor_width_px": "3008",
            "sensor_height_px": "3008",
        },
        "Observatory.Camera.Main B": {
            "pixel_size_μm": "5.94",
            "sensor_width_px": "6248",
            "sensor_height_px": "4176",
        },
        "Observatory.Camera.Guider": {
            "pixel_size_μm": "3.75",
            "sensor_width_px": "1280",
            "sensor_height_px": "960",
        },
    })


def test_the_performance_envelope_is_none_without_active_equipment(observatory: Observatory) -> None:
    """Verify no telescope and camera means no envelope, not a made-up one."""
    assert ObservationReview(observatory).performance.get_envelope() is None


def test_changing_the_active_equipment_changes_every_limit_with_no_other_step(
    observatory: Observatory, app_config: AppConfiguration, tmp_path: Path
) -> None:
    """Verify the limits follow the equipment automatically.

    The requirement this tests: nothing about the limits is stored, so
    swapping the telescope, camera or guide scope is all it takes for
    every dependent limit to change.
    """
    (tmp_path / "science_library").mkdir()
    app_config.update_config({"Image Library": {"path": str(tmp_path / "science_library")}})
    _configure_two_rigs(app_config)

    before = ObservationReview(observatory).performance.get_envelope()
    app_config.update_config({
        "Observatory.Telescope": {"active_telescope": "Long"},
        "Observatory.Camera": {"default_primary_camera": "Main B"},
        "Observatory.GuideScope": {"active_guide_scope": "Guide 240"},
    })
    after = ObservationReview(observatory).performance.get_envelope()

    assert before.value("imaging_plate_scale") == pytest.approx(206.265 * 3.76 / 400.0)
    assert after.value("imaging_plate_scale") == pytest.approx(206.265 * 5.94 / 1000.0)
    assert before.value("guide_plate_scale") == pytest.approx(206.265 * 3.75 / 120.0)
    assert after.value("guide_plate_scale") == pytest.approx(206.265 * 3.75 / 240.0)
    assert before.equipment_fingerprint != after.equipment_fingerprint
    assert "telescope=short" in before.equipment_fingerprint
    assert "telescope=long" in after.equipment_fingerprint
    assert before.tracking_risk.plate_scale_arcsec_per_px == pytest.approx(206.265 * 3.76 / 400.0)
    assert after.tracking_risk.trailing_rms_arcsec == pytest.approx(1.25 * 206.265 * 5.94 / 1000.0)


def test_the_envelope_is_honest_about_data_a_new_setup_does_not_have_yet(
    observatory: Observatory, app_config: AppConfiguration, tmp_path: Path
) -> None:
    """Verify a setup with no frames or sessions gets no measured limits."""
    (tmp_path / "science_library").mkdir()
    app_config.update_config({"Image Library": {"path": str(tmp_path / "science_library")}})
    _configure_two_rigs(app_config)

    envelope = ObservationReview(observatory).performance.get_envelope()

    for name in ("guiding_rms_limit", "trailing_limit", "guide_snr_low_limit", "guiding_rms_high_limit"):
        assert envelope.value(name) is None
        assert envelope.thresholds[name].value is None
    assert envelope.tracking_risk.measured_target_count == 0
    assert len(envelope.tracking_risk.scores) == len(envelope.tracking_risk.dec_deg)


def test_compute_pointing_correction_delegates_with_astrometrics_config(observatory: Observatory) -> None:
    """Verify compute_pointing_correction forwards to the task function."""
    correction = observatory.mount._compute_pointing_correction(
        "frame-1", 180.0, 0.0, 180.0, 0.0, iteration=1
    )
    assert correction.converged is True


def test_compute_guiding_correction_raises_without_calibration(
    observatory: Observatory, app_config: AppConfiguration
) -> None:
    """Verify guiding correction raises with no calibration for the pairing."""
    _configure_active_rig(app_config)

    with pytest.raises(ConfigurationError, match="No GuiderCalibration"):
        observatory.guiding._compute_correction("frame-1", 5.0, 0.0)


def test_compute_guiding_correction_succeeds_with_saved_calibration(
    observatory: Observatory, app_config: AppConfiguration
) -> None:
    """Verify guiding correction resolves a saved calibration."""
    _configure_active_rig(app_config)

    calibration = GuiderCalibration(
        id="cal-1",
        camera_id="CamA",
        telescope_id="Rig A",
        arcsec_per_pixel=2.0,
        camera_angle_deg=0.0,
        ra_rate_arcsec_per_s=10.0,
        dec_rate_arcsec_per_s=10.0,
    )
    observatory.guiding._save_calibration(calibration)

    correction = observatory.guiding._compute_correction("frame-1", 5.0, 0.0)
    assert correction.pulse_ra_ms > 0


def test_compute_guiding_correction_auto_resolves_persisted_mount_model(
    observatory: Observatory, app_config: AppConfiguration
) -> None:
    """Verify guiding correction feeds forward the saved spectrum analysis.

    Unlike `pointing_model` (session-scoped, never auto-resolved), the
    active telescope's `GuidingSpectrumAnalysis` is standing state this
    object already holds, so `compute_guiding_correction` must resolve
    it automatically without the caller passing it explicitly.
    """
    from wayfindinglib.models.session.telemetry import GuidingSpectrumAnalysis

    _configure_active_rig(app_config)

    calibration = GuiderCalibration(
        id="cal-1",
        camera_id="CamA",
        telescope_id="Rig A",
        arcsec_per_pixel=2.0,
        camera_angle_deg=0.0,
        ra_rate_arcsec_per_s=10.0,
        dec_rate_arcsec_per_s=10.0,
    )
    observatory.guiding._save_calibration(calibration)
    observatory.guiding._save_spectrum_analysis(
        GuidingSpectrumAnalysis(
            sample_count=100,
            duration_s=3600.0,
            dominant_period_s=480.0,
            periodic_error_peak_to_peak_arcsec=10.0,
        )
    )

    # At phase=0.25, the modeled sinusoid peaks -- a feedforward pulse
    # is issued even with zero measured drift, well within the deadband.
    correction = observatory.guiding._compute_correction(
        "frame-2", 0.0, 0.0, elapsed_guiding_seconds=480.0 * 0.25
    )
    assert correction.pulse_ra_ms != 0
    assert correction.suppressed_by_deadband is False


def test_compute_pointing_correction_feeds_forward_a_passed_in_model(observatory: Observatory) -> None:
    """Verify pointing correction feeds forward a caller-supplied model.

    Unlike guiding's mount model, `pointing_model` is never auto-resolved
    -- it is session-scoped state the caller must supply explicitly.
    """
    from wayfindinglib.models.session.telemetry import MountPointingModel

    model = MountPointingModel(
        sample_count=10, raw_rms_arcsec=8.0, residual_rms_arcsec=0.0, id_arcsec=8.0, confidence="high"
    )

    without_model = observatory.mount._compute_pointing_correction(
        "frame-3", 180.0, 0.0, 180.0, -8.0 / 3600.0, iteration=1
    )
    with_model = observatory.mount._compute_pointing_correction(
        "frame-3", 180.0, 0.0, 180.0, -8.0 / 3600.0, iteration=1, pointing_model=model
    )

    assert without_model.model_predicted_error_arcsec is None
    assert with_model.unexplained_residual_arcsec == pytest.approx(0.0, abs=1e-6)


def test_save_and_active_guiding_spectrum_analysis_round_trip(
    observatory: Observatory, app_config: AppConfiguration, mocker: MockerFixture
) -> None:
    """Verify the standing spectrum analysis persists keyed by telescope."""
    from wayfindinglib.models.session.telemetry import GuidingSpectrumAnalysis

    _configure_active_rig(app_config)

    assert observatory._context.active_guiding_spectrum_analysis() is None

    analysis = GuidingSpectrumAnalysis(sample_count=10, duration_s=60.0)
    observatory.guiding._save_spectrum_analysis(analysis)

    persisted = observatory._context.active_guiding_spectrum_analysis()
    assert persisted is not None
    assert persisted.id == "Rig A"
    assert persisted.telescope_id == "Rig A"
    assert persisted.sample_count == 10


def test_pointing_model_query_delegates_to_the_task_module(
    mocker: MockerFixture, observatory: Observatory
) -> None:
    """Verify the pointing-model query forwards to the task module."""
    from wayfindinglib.tasks.control_tasks import pointing_log_ingestion

    fake_records = mocker.Mock()
    observatory._context.records = fake_records
    mocker.patch.object(observatory._context, "observer_location", return_value={"latitude": 40.0})
    mocker.patch.object(
        pointing_log_ingestion,
        "compute_pointing_model",
        return_value={"sample_count": 3, "raw_rms_arcsec": 2.0, "residual_rms_arcsec": 1.0},
    )

    result = ObservationReview(observatory).alignment.get_pointing_model("s1")

    assert result["sample_count"] == 3
    assert result["raw_rms_arcsec"] == pytest.approx(2.0)
    pointing_log_ingestion.compute_pointing_model.assert_called_once_with(
        observatory._context, fake_records, "s1"
    )


def test_records_lazily_builds_from_config(observatory: Observatory) -> None:
    """Verify `_records` lazily builds a real ControlRecordStore once."""
    from wayfindinglib.drivers.control_record_store import ControlRecordStore

    records = observatory._context.records
    assert isinstance(records, ControlRecordStore)
    assert observatory._context.records is records


def test_run_guider_calibration_persists_the_derived_calibration(
    observatory: Observatory, app_config: AppConfiguration
) -> None:
    """Verify run_guider_calibration sequences steps and saves the result."""
    from wayfindinglib.tasks.control_tasks.calibration_routines import GuiderCalibrationSteps

    _configure_active_rig(app_config)

    centroids = iter([(0.0, 0.0), (10.0, 0.0), (10.0, 0.0), (10.0, 8.0)])
    steps = GuiderCalibrationSteps(
        pulse_ra=lambda duration_sec: True,
        pulse_dec=lambda duration_sec: True,
        measure_guide_star_centroid=lambda: next(centroids),
    )

    assert observatory._context.active_guider_calibration() is None

    calibration = observatory.guiding._run_calibration(steps, "cal-1", "CamA", "Rig A", arcsec_per_pixel=2.0)

    persisted = observatory._context.active_guider_calibration()
    assert persisted is not None
    assert persisted.id == calibration.id
    assert persisted.ra_rate_arcsec_per_s == pytest.approx(calibration.ra_rate_arcsec_per_s)


def test_run_backlash_calibration_delegates_to_the_task_module(
    mocker: MockerFixture, observatory: Observatory
) -> None:
    """Verify run_backlash_calibration forwards to calibration_routines."""
    from wayfindinglib.tasks.control_tasks import calibration_routines

    steps = mocker.Mock()
    mocker.patch.object(calibration_routines, "run_backlash_calibration", return_value=150.0)

    result = observatory.guiding._run_backlash_calibration(steps)

    assert result == pytest.approx(150.0)
    calibration_routines.run_backlash_calibration.assert_called_once_with(
        steps, "north", "south", None, None, None, None
    )


def test_run_polar_alignment_assist_delegates_to_the_task_module(
    mocker: MockerFixture, observatory: Observatory
) -> None:
    """Verify run_polar_alignment_assist forwards attempts and latitude."""
    from wayfindinglib.tasks.control_tasks import calibration_routines

    mocker.patch.object(calibration_routines, "run_polar_alignment_assist", return_value="model")
    attempts = [{"ra": 1.0, "dec": 2.0}]

    result = observatory.mount._run_polar_alignment_assist(attempts, latitude_deg=39.7, longitude_deg=-105.0)

    assert result == "model"
    calibration_routines.run_polar_alignment_assist.assert_called_once_with(
        attempts, latitude_deg=39.7, longitude_deg=-105.0
    )


def test_run_polar_alignment_assist_defaults_latitude_from_observer_location(
    mocker: MockerFixture, observatory: Observatory
) -> None:
    """Verify a missing explicit latitude falls back to observer location."""
    from wayfindinglib.tasks.control_tasks import calibration_routines

    mocker.patch.object(
        observatory._context, "observer_location", return_value={"latitude": 39.7, "longitude": -105.0}
    )
    mocker.patch.object(calibration_routines, "run_polar_alignment_assist", return_value="model")
    attempts = [{"ra": 1.0, "dec": 2.0}]

    observatory.mount._run_polar_alignment_assist(attempts)

    calibration_routines.run_polar_alignment_assist.assert_called_once_with(
        attempts, latitude_deg=39.7, longitude_deg=-105.0
    )


def test_assess_safety_hysteresis_persists_across_calls_on_same_astrometrics(
    observatory: Observatory,
) -> None:
    """Verify the interface's SafetyMonitor carries hysteresis across calls."""
    rule_set = SafetyRuleSet(
        id="default",
        rules=[
            SafetyRule(
                id="wind", measurement="wind_speed_kph", comparison="greater_than", unsafe_threshold=40.0
            )
        ],
        settling_period_s=900,
    )
    observatory._context.butler.put(rule_set, "safety_rule_set", {"id": "default"})

    unsafe = observatory.safety._assess({"wind_speed_kph": (50.0, _NOW)}, now=_NOW)
    assert unsafe.verdict == SafetyVerdict.UNSAFE

    just_after = _NOW + timedelta(seconds=1)
    still_settling = observatory.safety._assess({"wind_speed_kph": (5.0, just_after)}, now=just_after)
    assert still_settling.verdict == SafetyVerdict.UNSAFE

    settled = _NOW + timedelta(seconds=900)
    cleared = observatory.safety._assess({"wind_speed_kph": (5.0, settled)}, now=settled)
    assert cleared.verdict == SafetyVerdict.SAFE


def test_refresh_safety_assessment_reflects_a_live_weather_reading(observatory: Observatory) -> None:
    """Verify refresh_safety_assessment's verdict tracks a fed weather reading.

    Proof the weather wiring is live, not just that `WeatherDriver` and
    `assess_safety` each exist independently:
    changing what the injected driver reports changes the verdict
    `refresh_safety_assessment` returns.
    """
    rule_set = SafetyRuleSet(
        id="default",
        rules=[
            SafetyRule(
                id="wind", measurement="wind_speed_kph", comparison="greater_than", unsafe_threshold=40.0
            )
        ],
        settling_period_s=1,
    )
    observatory._context.butler.put(rule_set, "safety_rule_set", {"id": "default"})

    class _FakeWeatherDriver:
        """A stand-in `WeatherDriver` returning a settable fixed reading."""

        def __init__(self) -> None:
            """Start with a safe wind reading."""
            self.reading = 5.0

        async def get_readings(self) -> dict[str, tuple[float, datetime]]:
            """Return the current fixed wind reading.

            Returns
            -------
            readings : `SensorReadings`
                A single `wind_speed_kph` reading, timestamped now.
            """
            return {"wind_speed_kph": (self.reading, datetime.now(UTC))}

    weather_driver = _FakeWeatherDriver()
    observatory._weather_driver = weather_driver

    safe = observatory.get_status(parts=["safety"]).safety.assessment
    assert safe.verdict == SafetyVerdict.SAFE

    weather_driver.reading = 50.0
    unsafe = observatory.get_status(parts=["safety"]).safety.assessment
    assert unsafe.verdict == SafetyVerdict.UNSAFE


def test_execute_safe_state_delegates_to_task_function(observatory: Observatory) -> None:
    """Verify execute_safe_state runs the ordered sequence, returns outcome."""
    enclosure = Enclosure(
        id="enc-1",
        enclosure_type=EnclosureType.ROLL_OFF_ROOF,
        park_azimuth_deg=180.0,
        park_altitude_deg=0.0,
    )
    steps = SafeStateSteps(
        abandon_exposure=lambda: True,
        stop_guiding=lambda: True,
        park_mount=lambda: True,
        get_mount_position=lambda: (0.0, 180.0),
        close_enclosure=lambda: True,
        warm_sensor=lambda: True,
        close_session=lambda: True,
        enclosure=enclosure,
    )
    outcome = observatory.safety._execute_safe_state("unsafe_verdict", steps)
    assert outcome.failed_step is None
    assert outcome.enclosure_closed is True


def test_shadowing_one_capability_leaves_the_others(observatory: Observatory) -> None:
    """Only the named capability changes, and the status shows it."""
    result = observatory.safety.set_mode("shadow", capabilities=["PLATE_SOLVE_ALIGNMENT"], reason="compare")

    assert result.applied == {ObservatoryCapability.PLATE_SOLVE_ALIGNMENT: DelegationState.SHADOWED}
    (entry,) = _policy(observatory).capability_delegations
    assert (entry.capability, entry.promotion_evidence_note) == ("PLATE_SOLVE_ALIGNMENT", "compare")


def test_shadow_mode_gives_up_every_command(observatory: Observatory) -> None:
    """What cannot be shadowed is handed back, not kept."""
    observatory.safety.set_mode("control")
    assert _policy(observatory).is_authoritative(ObservatoryCapability.OBSERVATORY_SAFETY)

    result = observatory.safety.set_mode("shadow")

    assert ObservatoryCapability.OBSERVATORY_SAFETY in result.rejected
    assert not any(map(_policy(observatory).is_authoritative, ObservatoryCapability))
    with pytest.raises(PermissionDeniedError):
        observatory.mount.stop()


@pytest.mark.parametrize(
    ("mode", "options"), [("controller", {}), ("control", {"capabilities": ["MOUNT_CONTROL", "DOME"]})]
)
def test_an_unknown_mode_or_capability_changes_nothing(
    observatory: Observatory, mode: str, options: dict
) -> None:
    """A wrong name is refused before anything is saved."""
    with pytest.raises(InvalidArgumentError):
        observatory.safety.set_mode(mode, **options)
    assert _policy(observatory).capability_delegations == []


def test_enter_monitoring_mode_always_fully_succeeds(observatory: Observatory) -> None:
    """Verify monitoring mode moves every capability to DELEGATED."""
    outcome = observatory.safety.set_mode("monitor", reason="going hands-off")

    assert outcome.rejected == {}
    assert all(state == DelegationState.DELEGATED for state in outcome.applied.values())
    assert len(outcome.applied) == len(ObservatoryCapability)


def test_the_session_hears_what_the_app_may_command(
    observatory: Observatory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mount and "anything at all" are two facts: a camera may be ours."""
    heard: list[tuple[bool, bool]] = []
    session = SimpleNamespace(set_commands_allowed=lambda *facts: heard.append(facts))
    monkeypatch.setattr(observatory._context, "_driver", session)

    observatory.safety.set_mode("control")
    observatory.safety.set_mode("monitor", capabilities=["MOUNT_CONTROL"])
    observatory.safety.set_mode("monitor")

    assert heard == [(True, True), (False, True), (False, False)]


def test_enter_controller_mode_reports_partial_success(observatory: Observatory) -> None:
    """Verify controller mode surfaces a partial SafetyModeResult.

    From a fresh
    policy, only OBSERVATORY_SAFETY and MOUNT_CONTROL can legally reach
    AUTHORITATIVE without first passing through SHADOWED -- the rest must
    be visibly rejected, not silently skipped or forced.
    """
    outcome = observatory.safety.set_mode("control")

    assert outcome.applied == {
        ObservatoryCapability.OBSERVATORY_SAFETY: DelegationState.AUTHORITATIVE,
        ObservatoryCapability.MOUNT_CONTROL: DelegationState.AUTHORITATIVE,
    }
    assert ObservatoryCapability.AUTOGUIDING in outcome.rejected
    assert observatory.get_status(parts=["safety"]).safety.delegation_policy.state_for(
        ObservatoryCapability.AUTOGUIDING
    ) == (DelegationState.DELEGATED)


def test_enter_controller_mode_fully_succeeds_once_shadowed_and_calibrated(
    observatory: Observatory, app_config: AppConfiguration
) -> None:
    """Verify controller mode fully succeeds once every precondition is met."""
    from wayfindinglib.models.equipment_and_site.focus_model import ApproachDirection, FocusModel

    _configure_active_rig(app_config)

    calibration = GuiderCalibration(
        id="cal-1",
        camera_id="CamA",
        telescope_id="Rig A",
        arcsec_per_pixel=2.0,
        camera_angle_deg=0.0,
        ra_rate_arcsec_per_s=10.0,
        dec_rate_arcsec_per_s=10.0,
    )
    observatory.guiding._save_calibration(calibration)
    InternalCalls(observatory._context).create_focus_model(
        FocusModel(
            id="focus-1",
            camera_id="CamA",
            telescope_id="Rig A",
            backlash_steps=0,
            approach_direction=ApproachDirection.INWARD,
            source_note="fitted in a test",
        )
    )

    for capability in (
        ObservatoryCapability.PLATE_SOLVE_ALIGNMENT,
        ObservatoryCapability.AUTOGUIDING,
        ObservatoryCapability.AUTOFOCUS,
    ):
        observatory.safety.set_mode("shadow", capabilities=[capability])

    outcome = observatory.safety.set_mode("control")

    assert outcome.rejected == {}
    assert all(state == DelegationState.AUTHORITATIVE for state in outcome.applied.values())


def test_connect_lazily_initializes_every_configured_driver(
    observatory: Observatory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify connect() lazily initializes the shared driver and succeeds.

    `._driver` (a bare alias for `.driver`) was retired: nothing
    in production reads it anymore -- `connect()` now loops over the
    five per-device-type driver properties, each of which lazily
    builds the shared session via `.driver` on its own.
    """
    monkeypatch.setenv("ASTROMETRICS_TESTING", "1")

    assert observatory.equipment.connect() is None
    assert observatory._driver is not None


def test_remote_methods_delegate_to_the_task_module(mocker: MockerFixture, observatory: Observatory) -> None:
    """Verify the queries and download_frames forward to the tasks."""
    from astrometricslib import Target
    from wayfindinglib.tasks.control_tasks import remote_transfer_tasks

    context = observatory._context
    context.remote_transfer_driver = mocker.Mock(
        resolve_remote_folder_name=lambda name: name.replace(" ", "_")
    )
    mocker.patch.object(remote_transfer_tasks, "list_remote_targets", return_value=["M_81", "Dark"])
    mocker.patch.object(
        remote_transfer_tasks, "list_remote_files_with_sizes", return_value=[("frame1.fits", 9)]
    )
    mocker.patch.object(remote_transfer_tasks, "check_remote_connection", return_value=True)
    mocker.patch.object(remote_transfer_tasks, "download_remote_targets", return_value=True)
    mocker.patch.object(remote_transfer_tasks, "sync_calibration_folder", return_value={"success": True})
    mocker.patch.object(remote_transfer_tasks, "sync_target_frames", return_value={"dry_run": True})
    mocker.patch.object(remote_transfer_tasks, "sync_all_remote_folders", return_value={"succeeded": []})

    assert list(observatory.remote.query_folders(kind="all")) == ["M_81", "Dark"]
    remote_transfer_tasks.list_remote_targets.assert_called_with(context)

    (remote_file,) = observatory.remote.query_files("M 81")
    assert (remote_file.path, remote_file.size_bytes) == ("frame1.fits", 9)
    remote_transfer_tasks.list_remote_files_with_sizes.assert_called_once_with(context, "M_81")

    assert observatory.get_status(parts=["remote"]).remote.reachable is True
    remote_transfer_tasks.check_remote_connection.assert_called_once_with(context)
    remote_transfer_tasks.check_remote_connection.return_value = False
    offline = observatory.get_status(parts=["remote"]).remote
    assert offline.reachable is False
    assert "not reachable" in offline.reason
    remote_transfer_tasks.check_remote_connection.return_value = True

    target = Target(id="M 81")
    assert observatory.remote.download_frames(target, force=True).model_dump() == {
        "success": True,
        "target": "M 81",
        "measurements": [],
    }
    remote_transfer_tasks.download_remote_targets.assert_called_once_with(
        context,
        "M 81",
        selected_files=None,
        log_callback=mocker.ANY,
        incremental=False,
        measurement_summaries=[],
    )
    assert observatory.remote.download_frames(kind="dark").model_dump() == {"success": True}
    remote_transfer_tasks.sync_calibration_folder.assert_called_once_with(context, "Dark")
    assert observatory.remote.download_frames(target, dry_run=True).model_dump() == {"dry_run": True}
    remote_transfer_tasks.sync_target_frames.assert_called_once_with(context, "M 81", True)
    assert observatory.remote.download_frames().model_dump() == {"succeeded": []}
    remote_transfer_tasks.sync_all_remote_folders.assert_called_once_with(context, None)


def test_remote_query_files_refuses_a_folder_that_is_not_listed(
    mocker: MockerFixture, observatory: Observatory
) -> None:
    """Verify a made-up folder name never reaches the remote shell."""
    from astrometricslib.exceptions import NotFoundError
    from wayfindinglib.tasks.control_tasks import remote_transfer_tasks

    observatory._context.remote_transfer_driver = mocker.Mock(resolve_remote_folder_name=lambda name: name)
    mocker.patch.object(remote_transfer_tasks, "list_remote_targets", return_value=["M_81"])
    mocker.patch.object(remote_transfer_tasks, "check_remote_connection", return_value=True)
    listing = mocker.patch.object(remote_transfer_tasks, "list_remote_files_with_sizes")

    with pytest.raises(NotFoundError):
        observatory.remote.query_files("M_81; rm -rf ~")
    listing.assert_not_called()


def test_download_frames_refuses_arguments_its_case_does_not_use(observatory: Observatory) -> None:
    """Verify download_frames rejects arguments its case ignores."""
    from astrometricslib import Target
    from astrometricslib.exceptions import InvalidArgumentError

    with pytest.raises(InvalidArgumentError, match="dry_run"):
        observatory.remote.download_frames(dry_run=True)
    with pytest.raises(InvalidArgumentError, match="not both"):
        observatory.remote.download_frames(Target(id="M 81"), kind="dark")
    with pytest.raises(InvalidArgumentError, match="dry_run"):
        observatory.remote.download_frames(Target(id="M 81"), files=["a.fits"], dry_run=True)


def test_download_frames_of_one_target_always_records_a_job(
    mocker: MockerFixture, observatory: Observatory
) -> None:
    """Verify every copy of one target records a job."""
    from astrometricslib import Target
    from wayfindinglib.tasks.control_tasks import remote_sync, remote_transfer_tasks

    mocker.patch.object(remote_transfer_tasks, "download_remote_targets", return_value=True)
    recorded = mocker.spy(remote_sync, "registered_job")

    target = Target(id="M 81")
    assert observatory.remote.download_frames(target, files=["a.fits"]).model_dump() == {
        "success": True,
        "target": "M 81",
        "measurements": [],
    }
    observatory.remote.download_frames(target, force=True)

    assert [call.kwargs["target_id"] for call in recorded.call_args_list] == ["M 81", "M 81"]


def test_remote_transfer_driver_lazily_builds_stellarmate_interface(observatory: Observatory) -> None:
    """Verify remote_transfer_driver builds a cached StellarMateInterface.

    `control._remote_transfer_driver` resolves once from
    config (default ``"stellarmate"``) instead of every
    `remote_transfer_tasks.py` function constructing its own instance.
    """
    from wayfindinglib.drivers.interfaces.remote_transfer_driver import RemoteTransferDriver
    from wayfindinglib.drivers.stellarmate_interface import StellarMateInterface

    driver = observatory._remote_transfer_driver
    assert isinstance(driver, StellarMateInterface)
    assert isinstance(driver, RemoteTransferDriver)
    assert driver.driver_name == "stellarmate"
    assert observatory._remote_transfer_driver is driver


def test_remote_transfer_driver_can_be_injected_for_tests(
    mocker: MockerFixture, observatory: Observatory
) -> None:
    """Verify the setter overrides the lazily-built driver."""
    fake_driver = mocker.Mock()
    observatory._remote_transfer_driver = fake_driver
    assert observatory._remote_transfer_driver is fake_driver


def test_unassociated_folder_listing_delegates_to_the_task_module(
    mocker: MockerFixture, observatory: Observatory
) -> None:
    """Verify the unassociated folder query hands the context to the task."""
    from wayfindinglib.tasks.control_tasks import remote_transfer_tasks

    mocker.patch.object(
        remote_transfer_tasks, "discover_unassociated_remote_targets", return_value=["Unassociated"]
    )

    assert list(observatory.remote.query_folders(kind="unassociated")) == ["Unassociated"]
    remote_transfer_tasks.discover_unassociated_remote_targets.assert_called_once_with(observatory._context)


def test_list_camera_profiles_and_get_equipment_configuration(
    observatory: Observatory, app_config: AppConfiguration
) -> None:
    """Verify the two equipment-config methods report the active rig."""
    app_config.update_config({
        "Observatory.Telescope": {"focal_length_mm": "450.0", "focal_ratio": "6.0"},
        "Observatory.Camera": {"models": "CamA", "default_primary_camera": "CamA"},
        "Observatory.Camera.CamA": {
            "pixel_size_μm": "3.76",
            "sensor_width_px": "6248",
            "sensor_height_px": "4176",
        },
    })

    profiles = observatory.get_status(parts=["equipment"]).equipment.camera_profiles
    assert len(profiles) == 1
    assert profiles[0]["name"] == "CamA"

    configuration = observatory.get_status(parts=["equipment"]).equipment.configuration
    assert configuration is not None
    assert configuration["camera"]["name"] == "CamA"


def test_save_and_get_commissioning_runs_round_trips(observatory: Observatory) -> None:
    """Verify commissioning runs record and are returned by get_all."""
    from wayfindinglib.models.policy.commissioning import CommissioningObservation, CommissioningRun

    run = CommissioningRun(
        id="run-1",
        phase=1,
        drill_name="phase1_device_state_survey",
        observations=[
            CommissioningObservation(
                criterion="Every device reports a summary state",
                observed_value="ENABLED",
                expected="any valid state",
                passed=True,
            )
        ],
    )
    observatory.equipment._save_commissioning_run(run)

    runs = observatory.get_status(parts=["equipment"]).equipment.commissioning_runs
    assert len(runs) == 1
    assert runs[0].id == "run-1"
    assert runs[0].all_passed() is True


def test_get_safety_rule_set_returns_none_when_unconfigured(observatory: Observatory) -> None:
    """Verify an unconfigured safety rule set reports None, not a default."""
    assert observatory.get_status(parts=["safety"]).safety.rule_set is None


def test_save_and_get_safety_rule_set_round_trips(observatory: Observatory) -> None:
    """Verify a saved safety rule set is returned by get_safety_rule_set."""
    from wayfindinglib.models.policy.safety import SafetyRule, SafetyRuleSet

    rule_set = SafetyRuleSet(
        id="default",
        rules=[
            SafetyRule(
                id="rule-1",
                measurement="wind_speed_kph",
                comparison="greater_than",
                unsafe_threshold=40.0,
            )
        ],
    )
    observatory.safety._save_rule_set(rule_set)

    fetched = observatory.get_status(parts=["safety"]).safety.rule_set
    assert fetched is not None
    assert fetched.id == "default"
    assert fetched.rules[0].measurement == "wind_speed_kph"


def test_non_hardware_methods_do_not_reference_indi_driver() -> None:
    """Verify non-hardware methods never reference the INDI layer.

    A static source-text scan, mirroring
    `test_planning.py::test_planning_module_tree_imports_no_device_driver`:
    a runtime `sys.modules` snapshot is order-dependent (other tests in
    the same session legitimately import INDI modules to exercise
    hardware operations), so this checks each non-hardware method's own
    source text instead, which is deterministic regardless of what else
    has run in the process. An operator inspecting safety, calibration,
    or delegation state should not need a connected telescope to do so.
    """
    import inspect

    non_hardware_methods = [
        equipment.EquipmentControl.get_settings,
        equipment.EquipmentControl.update_settings,
        mount.MountControl._compute_pointing_correction,
        guiding.GuidingControl._compute_correction,
        guiding.GuidingControl._save_calibration,
        InternalCalls.create_focus_model,
        safety.SafetyControl._assess,
        safety.SafetyControl._execute_safe_state,
        safety.SafetyControl.set_mode,
    ]
    forbidden_substrings = ("wayfindinglib.drivers.indi", "import PyIndi", "from PyIndi")

    offending = []
    for method in non_hardware_methods:
        source = inspect.getsource(method)
        if any(needle in source for needle in forbidden_substrings):
            offending.append(method.__name__)

    assert offending == []


def test_mount_driver_slew_end_to_end_against_simulator(observatory: Observatory) -> None:
    """Exercise slew/park/unpark/tracking/abort through the real driver stack.

    `observatory.mount.slew()` -> `hardware_operations` ->
    the `MountDriver` ABC -> `IndiMountDriver` -> `SimulatorIndiInterface`,
    confirming parity with pre-redesign behavior end to end rather than
    only against a duck-typed fake manager.
    """
    from wayfindinglib.drivers.simulators.indi_simulator import SimulatorIndiInterface

    observatory._driver = SimulatorIndiInterface(config=observatory._context.config)
    observatory.safety.set_mode("control", capabilities=["MOUNT_CONTROL"])

    assert observatory.mount.slew(SkyPosition(ra_deg=150.0, dec_deg=20.0)) is None
    assert observatory.mount.set_tracking(True) is None
    assert observatory.mount.park() is None
    assert observatory.mount.unpark() is None
    assert observatory.mount.stop() is None


def test_mount_driver_commands_refused_when_not_authoritative(observatory: Observatory) -> None:
    """Verify mount commands are refused by default (monitoring mode).

    `MOUNT_CONTROL` defaults to `DELEGATED`, not `AUTHORITATIVE` -- this
    is the concrete mechanism behind "wayfindinglib starts in
    monitoring mode": hardware commands fail closed until the operator
    explicitly promotes the capability.
    """
    from wayfindinglib.drivers.simulators.indi_simulator import SimulatorIndiInterface

    observatory._driver = SimulatorIndiInterface(config=observatory._context.config)

    with pytest.raises(PermissionDeniedError, match="MOUNT_CONTROL"):
        observatory.mount.slew(SkyPosition(ra_deg=150.0, dec_deg=20.0))


def test_focuser_and_filter_wheel_end_to_end_against_simulator(observatory: Observatory) -> None:
    """Exercise focuser/filter-wheel commands through the real driver stack.

    `observatory.imaging.move_focuser()`/`.set_filter()` ->
    `hardware_operations`
    -> the `FocuserDriver`/`FilterWheelDriver` ABCs -> the INDI adapters ->
    `SimulatorIndiInterface`, confirming parity with pre-redesign behavior.
    """
    from wayfindinglib.drivers.simulators.indi_simulator import SimulatorIndiInterface
    from wayfindinglib.models.policy.delegation import CapabilityDelegation, DelegationPolicy

    observatory._driver = SimulatorIndiInterface(config=observatory._context.config)
    # Persisted directly rather than via safety.update(): AUTOFOCUS
    # and CAPTURE_ORCHESTRATION each have their own multi-step validity-rule
    # promotion path (covered by their own dedicated tests), orthogonal to
    # what this test verifies -- that the driver plumbing works once a
    # capability is AUTHORITATIVE.
    observatory._context.butler.put(
        DelegationPolicy(
            id="default",
            capability_delegations=[
                CapabilityDelegation(
                    capability=ObservatoryCapability.AUTOFOCUS, state=DelegationState.AUTHORITATIVE
                ),
                CapabilityDelegation(
                    capability=ObservatoryCapability.CAPTURE_ORCHESTRATION,
                    state=DelegationState.AUTHORITATIVE,
                ),
            ],
        ),
        "delegation_policy",
        {"id": "default"},
    )

    assert observatory.imaging.move_focuser(50) is None
    assert observatory.get_status(parts=["imaging"]).imaging.focuser_position == 0
    assert observatory.imaging.set_filter("Luminance") is None
    assert "Luminance" in observatory.get_status(parts=["imaging"]).imaging.filter_names


def test_stop_capture_ends_a_running_capture_against_simulator(observatory: Observatory) -> None:
    """`observatory.imaging.stop` ends a long run started by the app.

    The run is on a thread with 30 s exposures. The stop must return at
    once, the run must end as stopped, and a second stop must do nothing.
    """
    import threading
    import time

    from wayfindinglib.drivers.simulators.indi_simulator import SimulatorIndiInterface
    from wayfindinglib.models.policy.delegation import CapabilityDelegation, DelegationPolicy

    observatory._driver = SimulatorIndiInterface(config=observatory._context.config)
    observatory._context.butler.put(
        DelegationPolicy(
            id="default",
            capability_delegations=[
                CapabilityDelegation(
                    capability=ObservatoryCapability.CAPTURE_ORCHESTRATION,
                    state=DelegationState.AUTHORITATIVE,
                ),
            ],
        ),
        "delegation_policy",
        {"id": "default"},
    )
    assert observatory.get_status(parts=["imaging"]).imaging.capture_running is False
    assert observatory.imaging.stop() is None
    results: list = []
    thread = threading.Thread(target=lambda: results.append(observatory.imaging.capture(30.0, count=5)))
    thread.start()
    deadline = time.monotonic() + 5.0
    while not observatory._context.capture_runs.is_running() and time.monotonic() < deadline:
        time.sleep(0.01)

    observatory.imaging.stop()
    thread.join(timeout=5.0)

    assert not thread.is_alive()
    assert results[0].stopped is True
    assert observatory.get_status(parts=["imaging"]).imaging.capture_running is False


def test_focuser_and_filter_wheel_commands_refused_when_not_authoritative(
    observatory: Observatory,
) -> None:
    """Verify focuser/filter-wheel commands fail closed by default."""
    from wayfindinglib.drivers.simulators.indi_simulator import SimulatorIndiInterface

    observatory._driver = SimulatorIndiInterface(config=observatory._context.config)

    with pytest.raises(PermissionDeniedError, match="AUTOFOCUS"):
        observatory.imaging.move_focuser(50)
    with pytest.raises(PermissionDeniedError, match="CAPTURE_ORCHESTRATION"):
        observatory.imaging.set_filter("Luminance")


def test_mount_and_imaging_status_together_match_the_single_driver_read(observatory: Observatory) -> None:
    """Verify the separate reads together match the old single-call status.

    Regression-sensitive point: the mount and the imaging part of the
    status read through separate drivers
    (`mount_driver`, `filter_wheel_driver`, `focuser_driver`,
    `camera_driver`) instead of one `IndiInterface.get_status()` call.
    Since nothing here changes the simulator's state between the reads,
    the two together must produce the same values. The position is in
    degrees now, so the display texts are left out of the comparison.
    """
    from wayfindinglib.drivers.simulators.indi_simulator import SimulatorIndiInterface

    observatory._driver = SimulatorIndiInterface(config=observatory._context.config)

    golden = observatory._driver.get_status().model_dump(by_alias=True)
    golden.pop("guidingHistory", None)  # The backend's TelescopeService adds this.
    for display_text in ("ra", "dec", "altitude", "azimuth"):
        golden.pop(display_text)

    mount = observatory.get_status(parts=["mount"]).mount
    imaging = observatory.get_status(parts=["imaging"]).imaging
    reassembled = {
        **mount.model_dump(
            by_alias=True,
            exclude={
                "ra_deg",
                "dec_deg",
                "altitude_deg",
                "azimuth_deg",
                "polar_alignment",
                "last_alignment_at",
            },
        ),
        "cameraStatus": imaging.camera_status,
        "filter": imaging.current_filter,
        "focuserPosition": imaging.focuser_position,
        "cameraTemperature": imaging.camera_temperature,
    }

    assert reassembled == golden


def test_capture_image_and_guide_camera_end_to_end_against_simulator(observatory: Observatory) -> None:
    """Exercise imaging.capture, guiding.capture and mount._sync end to end.

    `observatory.imaging.capture()`/`observatory.guiding.capture()`/`observatory.mount._sync()`
    -> `hardware_operations` -> the `CameraDriver`/`MountDriver` ABCs ->
    the INDI adapters -> `SimulatorIndiInterface`.
    """
    from wayfindinglib.drivers.simulators.indi_simulator import SimulatorIndiInterface
    from wayfindinglib.models.policy.delegation import CapabilityDelegation, DelegationPolicy

    observatory._driver = SimulatorIndiInterface(config=observatory._context.config)
    observatory._context.butler.put(
        DelegationPolicy(
            id="default",
            capability_delegations=[
                CapabilityDelegation(
                    capability=ObservatoryCapability.CAPTURE_ORCHESTRATION,
                    state=DelegationState.AUTHORITATIVE,
                ),
                CapabilityDelegation(
                    capability=ObservatoryCapability.AUTOGUIDING, state=DelegationState.AUTHORITATIVE
                ),
                CapabilityDelegation(
                    capability=ObservatoryCapability.PLATE_SOLVE_ALIGNMENT,
                    state=DelegationState.AUTHORITATIVE,
                ),
            ],
        ),
        "delegation_policy",
        {"id": "default"},
    )

    assert observatory.imaging.capture(0.01).frames_captured == 1
    assert observatory.guiding.capture(1.0) is None
    assert observatory.guiding._get_image() is None
    assert observatory.mount._sync(SkyPosition(ra_deg=150.0, dec_deg=20.0)) is None


def test_capture_image_and_mount_sync_refused_when_not_authoritative(observatory: Observatory) -> None:
    """Verify capture/sync commands fail closed by default."""
    from wayfindinglib.drivers.simulators.indi_simulator import SimulatorIndiInterface

    observatory._driver = SimulatorIndiInterface(config=observatory._context.config)

    with pytest.raises(PermissionDeniedError, match="CAPTURE_ORCHESTRATION"):
        observatory.imaging.capture(1.0)
    with pytest.raises(PermissionDeniedError, match="AUTOGUIDING"):
        observatory.guiding.capture(1.0)
    with pytest.raises(PermissionDeniedError, match="PLATE_SOLVE_ALIGNMENT"):
        observatory.mount._sync(SkyPosition(ra_deg=150.0, dec_deg=20.0))


def test_enclosure_state_and_commands_against_simulator(observatory: Observatory) -> None:
    """Exercise enclosure state/authority gating through the real driver stack.

    `observatory.get_status(parts=["safety"]).safety`/`.open_enclosure()`/
    `.close_enclosure()` -> `hardware_operations` -> `EnclosureDriver` ->
    `IndiEnclosureDriver` -> `SimulatorIndiInterface`. No dome/roof
    device is simulated today, so the enclosure state honestly
    reports `UNKNOWN` (absence of information is not safety) rather than a
    fabricated open/closed value.
    """
    from wayfindinglib.drivers.simulators.indi_simulator import SimulatorIndiInterface
    from wayfindinglib.models.equipment_and_site.enclosure import EnclosureState

    observatory._driver = SimulatorIndiInterface(config=observatory._context.config)

    assert observatory.get_status(parts=["safety"]).safety.enclosure_state == EnclosureState.UNKNOWN


def test_enclosure_commands_refused_when_not_authoritative(observatory: Observatory) -> None:
    """Verify open_enclosure/close_enclosure fail closed by default."""
    from wayfindinglib.drivers.simulators.indi_simulator import SimulatorIndiInterface

    observatory._driver = SimulatorIndiInterface(config=observatory._context.config)

    with pytest.raises(PermissionDeniedError, match="OBSERVATORY_SAFETY"):
        observatory.safety._open_enclosure()
    with pytest.raises(PermissionDeniedError, match="OBSERVATORY_SAFETY"):
        observatory.safety._close_enclosure()


def test_close_enclosure_refuses_when_mount_outside_clearance(
    observatory: Observatory, mocker: MockerFixture
) -> None:
    """Verify close_enclosure refuses rather than closing on the mount.

    This is the interlock before closing. It asserts refusal, not just the
    happy path --
    a mount position far from the configured park position must reject
    the close through the real `observatory.safety._close_enclosure` ->
    `hardware_operations.close_enclosure` ->
    `enclosure_control.can_close_enclosure` interlock chain, not just
    the unit-level fakes in `test_hardware_operations.py`. The mount's
    reported position is stubbed directly (rather than driven through
    the simulator's real slew physics) so the test asserts the
    interlock wiring, not incidental simulator behavior.
    """
    from wayfindinglib.drivers.interfaces.mount_driver import MountStatus
    from wayfindinglib.drivers.simulators.indi_simulator import SimulatorIndiInterface
    from wayfindinglib.models.equipment_and_site.enclosure import Enclosure, EnclosureType
    from wayfindinglib.models.policy.delegation import CapabilityDelegation, DelegationPolicy

    observatory._driver = SimulatorIndiInterface(config=observatory._context.config)
    stub_mount_driver = mocker.Mock()
    stub_mount_driver.get_status = mocker.AsyncMock(
        return_value=MountStatus(
            ra="00:00:00",
            dec="+00:00:00",
            altitude="0° 0′ 0″",
            azimuth="0° 0′ 0″",
            trackingStatus="Tracking",
        )
    )
    observatory._mount_driver = stub_mount_driver
    observatory._context.butler.put(
        DelegationPolicy(
            id="default",
            capability_delegations=[
                CapabilityDelegation(
                    capability=ObservatoryCapability.OBSERVATORY_SAFETY,
                    state=DelegationState.AUTHORITATIVE,
                ),
            ],
        ),
        "delegation_policy",
        {"id": "default"},
    )
    observatory._context.butler.put(
        Enclosure(
            id="enc-1",
            enclosure_type=EnclosureType.ROLL_OFF_ROOF,
            park_azimuth_deg=180.0,
            park_altitude_deg=45.0,
            clearance_tolerance_deg=2.0,
        ),
        "enclosure",
        {"id": "enc-1"},
    )

    with pytest.raises(ConflictError, match="clearance"):
        observatory.safety._close_enclosure()


def test_remote_query_folders_keeps_only_the_folder_a_name_refers_to(observatory: Observatory) -> None:
    """A folder query with a name returns the one folder the copy would use."""
    from unittest.mock import MagicMock

    driver = MagicMock()
    driver.list_remote_targets.return_value = ["M_42", "Dark", "NGC 7000"]
    driver.resolve_remote_folder_name.side_effect = lambda name: (
        name.replace(" ", "_") if name == "M 42" else name
    )
    observatory._remote_transfer_driver = driver

    assert list(observatory.remote.query_folders(kind="all", text="M 42")) == ["M_42"]
    assert list(observatory.remote.query_folders(kind="calibration", text="dark")) == ["Dark"]
    assert list(observatory.remote.query_folders(text="M 31")) == []


def _quiet_guider(mocker: MockerFixture) -> GuidingDriver:
    """Stand in for a guider with nothing new, so no reader of PHD2 starts.

    Returns
    -------
    driver : `GuidingDriver`
        The stand-in.
    """
    driver = mocker.MagicMock(spec=GuidingDriver)
    driver.read_samples = mocker.AsyncMock(return_value=GuidingReading())
    return driver


def test_another_programs_alignment_is_stored_as_syncs_and_polar_runs(
    observatory: Observatory, mocker: MockerFixture
) -> None:
    """Syncs by other programs and a polar run become stored records."""
    driver = mocker.MagicMock()
    driver.drain_external_syncs.return_value = [
        {"time": 1000.0, "status": "aligned", "delta_ra_arcsec": 12.5, "delta_dec_arcsec": -8.3}
    ]
    driver.status = {"TARGET_NAME": "M31"}
    driver.drain_polar_alignment.return_value = {
        "status": "aligned",
        "total_error_arcsec": 42.0,
        "alt_error_arcsec": 30.0,
        "az_error_arcsec": -29.0,
        "pole_ra": 1.0,
        "pole_dec": 89.0,
        "paa_points": [],
        "timestamp": 1001.0,
    }
    observatory._driver = driver
    observatory._context._guiding_driver = _quiet_guider(mocker)

    external_alignment.store_external_records(observatory._context)

    (attempt,) = observatory._context.records.get_alignment_attempts(limit=5)
    assert attempt["status"] == "aligned"
    assert attempt["delta_ra_arcsec"] == pytest.approx(12.5)
    assert attempt["target_name"] == "M31"
    assert observatory._context.records.get_polar_alignments(limit=1)[0][
        "total_error_arcsec"
    ] == pytest.approx(42.0)


def test_nothing_queued_stores_nothing(observatory: Observatory, mocker: MockerFixture) -> None:
    """An empty queue leaves the records as they are."""
    driver = mocker.MagicMock()
    driver.drain_external_syncs.return_value = []
    driver.drain_polar_alignment.return_value = None
    observatory._driver = driver
    observatory._context._guiding_driver = _quiet_guider(mocker)

    external_alignment.store_external_records(observatory._context)

    assert observatory._context.records.get_alignment_attempts(limit=5) == []


def test_get_polar_alignment_prefers_the_live_run_then_the_last_stored_one(
    observatory: Observatory, mocker: MockerFixture
) -> None:
    """A live run wins; then the last stored run; then idle."""
    driver = mocker.MagicMock()
    driver.get_polar_alignment_status.return_value = {"status": "idle", "paaPoints": []}
    observatory._driver = driver
    assert external_alignment.read_polar_alignment(observatory._context).status == "idle"

    observatory._context.records.record_polar_alignment({
        "status": "aligned",
        "total_error_arcsec": 42.0,
        "alt_error_arcsec": 30.0,
        "az_error_arcsec": -29.0,
        "pole_ra": 1.0,
        "pole_dec": 89.0,
        "paa_points": [],
        "timestamp": 1001.0,
    })
    stored = external_alignment.read_polar_alignment(observatory._context)
    assert stored.status == "aligned"
    assert stored.total_error_arcsec == pytest.approx(42.0)

    driver.get_polar_alignment_status.return_value = {
        "status": "in_progress",
        "totalErrorArcsec": 99.0,
        "paaPoints": [],
    }
    assert external_alignment.read_polar_alignment(observatory._context).total_error_arcsec == pytest.approx(
        99.0
    )


def _calibration(**changes: object) -> GuiderCalibration:
    """Build a guider calibration record for the tests.

    Returns
    -------
    calibration : `GuiderCalibration`
        A valid record, with `changes` applied.
    """
    fields = {
        "id": "phd2-1",
        "camera_id": "CamA",
        "telescope_id": "Rig A",
        "arcsec_per_pixel": 2.0,
        "camera_angle_deg": 12.5,
        "ra_rate_arcsec_per_s": 14.0,
        "dec_rate_arcsec_per_s": 13.0,
        "source_note": "PHD2 calibration of 2026-11-01",
        **changes,
    }
    return GuiderCalibration(**fields)


def _focus_model(**changes: object) -> FocusModel:
    """Build a focus model record for the tests.

    Returns
    -------
    focus_model : `FocusModel`
        A valid record, with `changes` applied.
    """
    fields = {
        "id": "focus-9",
        "camera_id": "CamA",
        "telescope_id": "Rig A",
        "backlash_steps": 40,
        "approach_direction": "inward",
        "source_note": "Autofocus run of 2026-11-01",
        **changes,
    }
    return FocusModel(**fields)


def test_create_guider_calibration_saves_a_record_with_its_source_note(observatory: Observatory) -> None:
    """A guider calibration made elsewhere is saved and read back whole."""
    recorded = InternalCalls(observatory._context).create_guider_calibration(_calibration())

    saved = {record.id: record for record in observatory._context.butler.get_all("guider_calibration")}
    assert saved["phd2-1"] == recorded
    assert saved["phd2-1"].source_note == "PHD2 calibration of 2026-11-01"
    assert saved["phd2-1"].camera_angle_deg == pytest.approx(12.5)
    with pytest.raises(InvalidArgumentError, match="force=True"):
        InternalCalls(observatory._context).create_guider_calibration(_calibration())
    InternalCalls(observatory._context).create_guider_calibration(
        _calibration(camera_angle_deg=1.0), force=True
    )


@pytest.mark.parametrize(
    "changes",
    [{"arcsec_per_pixel": 150.0}, {"ra_rate_arcsec_per_s": 2000.0}, {"source_note": "  "}, {"id": ""}],
)
def test_create_guider_calibration_refuses_invalid_values(observatory: Observatory, changes: dict) -> None:
    """A value out of the library's range, or a missing note, saves nothing."""
    with pytest.raises(InvalidArgumentError):
        InternalCalls(observatory._context).create_guider_calibration(_calibration(**changes))

    assert [r.id for r in observatory._context.butler.get_all("guider_calibration")] == []


def test_create_focus_model_saves_a_record_with_filter_offsets(observatory: Observatory) -> None:
    """A focus model made elsewhere is saved with its offsets and note."""
    from wayfindinglib.models.equipment_and_site.focus_model import FilterFocusOffset

    recorded = InternalCalls(observatory._context).create_focus_model(
        _focus_model(
            thermal_coefficient_steps_per_c=-3.5,
            filter_offsets=[
                FilterFocusOffset(filter="L", offset_steps=0),
                FilterFocusOffset(filter="Ha", offset_steps=12),
            ],
        )
    )

    saved = {record.id: record for record in observatory._context.butler.get_all("focus_model")}
    assert saved["focus-9"] == recorded
    assert saved["focus-9"].offset_for_filter("Ha") == 12
    assert saved["focus-9"].source_note == "Autofocus run of 2026-11-01"


@pytest.mark.parametrize(
    "changes",
    [{"backlash_steps": 200000}, {"thermal_coefficient_steps_per_c": 20000.0}, {"source_note": ""}],
)
def test_create_focus_model_refuses_invalid_values(observatory: Observatory, changes: dict) -> None:
    """A value out of the library's range, or a missing note, saves nothing."""
    with pytest.raises(InvalidArgumentError):
        InternalCalls(observatory._context).create_focus_model(_focus_model(**changes))

    assert observatory._context.butler.get_all("focus_model") == []


def test_the_query_reads_list_every_saved_record_oldest_first(observatory: Observatory) -> None:
    """The two query reads list all pairings, not only the active one."""
    assert len(InternalCalls(observatory._context).query_guider_calibrations()) == 0
    assert len(InternalCalls(observatory._context).query_focus_models()) == 0
    for day, camera in ((3, "Cam B"), (1, "Cam A")):
        InternalCalls(observatory._context).create_guider_calibration(
            _calibration(id=f"cal-{day}", camera_id=camera, calibrated_at=datetime(2026, 10, day, tzinfo=UTC))
        )
        InternalCalls(observatory._context).create_focus_model(
            _focus_model(
                id=f"focus-{day}", camera_id=camera, calibrated_at=datetime(2026, 10, day, tzinfo=UTC)
            )
        )

    internal = InternalCalls(observatory._context)
    assert [record.id for record in internal.query_guider_calibrations()] == [
        "cal-1",
        "cal-3",
    ]
    assert [record.id for record in internal.query_focus_models()] == [
        "focus-1",
        "focus-3",
    ]


def test_the_mount_status_tells_when_the_newest_alignment_was_made(observatory: Observatory) -> None:
    """The time moves with each stored alignment, of either kind."""
    from wayfindinglib.drivers.simulators.indi_simulator import SimulatorIndiInterface

    observatory._driver = SimulatorIndiInterface(config=observatory._context.config)
    assert observatory.get_status(parts=["mount"]).mount.last_alignment_at is None

    records = observatory._context.records
    records.record_alignment_attempt({"timestamp": 1000.0, "delta_ra_arcsec": 20.0, "delta_dec_arcsec": 5.0})
    assert observatory.get_status(parts=["mount"]).mount.last_alignment_at.timestamp() == pytest.approx(
        1000.0
    )

    records.record_polar_alignment({"timestamp": 2000.0, "total_error_arcsec": 42.0})
    mount = observatory.get_status(parts=["mount"]).mount
    assert mount.last_alignment_at.timestamp() == pytest.approx(2000.0)
    assert mount.polar_alignment.total_error_arcsec == pytest.approx(42.0)


def test_the_status_reads_only_the_parts_asked_for(
    observatory: Observatory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unknown part is refused, and an unasked part stays `None`."""
    from wayfindinglib.tasks.control_tasks import hardware_operations

    monkeypatch.setattr(
        hardware_operations, "mount_status", lambda context: pytest.fail("the mount was read")
    )
    status = observatory.get_status(parts=["safety"])
    assert status.safety is not None
    assert status.mount is None and status.device_properties is None
    with pytest.raises(InvalidArgumentError, match="device_properties"):
        observatory.get_status(parts=["dome"])


def test_a_silent_safety_device_does_not_hide_who_may_command(
    observatory: Observatory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command buttons need the policy even when a sensor is off."""
    from astrometricslib.exceptions import HardwareError
    from wayfindinglib.tasks.control_tasks import hardware_operations

    def fail(context: object) -> None:
        """Stand in for a device that is switched off.

        Raises
        ------
        HardwareError
            Always.
        """
        raise HardwareError("off")

    monkeypatch.setattr(hardware_operations, "refresh_safety_assessment", fail)
    monkeypatch.setattr(hardware_operations, "enclosure_state", fail)
    safety_status = observatory.get_status(parts=["safety"]).safety
    assert safety_status.delegation_policy is not None
    assert (safety_status.assessment, safety_status.enclosure_state) == (None, None)
