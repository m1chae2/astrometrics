"""Purpose: Test the simulator's made-up guider calibration and focus model.

Description: Every test uses a temporary settings file and a temporary
wayfinding library, so no real library or database is read or written. The
starting policy is like the user's real one: one row, ``MOUNT_CONTROL``
``DELEGATED``. The backend's real-versus-simulated decision is tested in
``backend/tests/test_observatory_source.py``.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from astrometricslib import AppConfiguration
from astrometricslib.exceptions import ConfigurationError, PermissionDeniedError
from simulator import record_simulated_calibrations
from simulator.errors import GuardError
from simulator.simulated_calibration import (
    SIMULATED_GUIDE_RATE_ARCSEC_PER_SEC,
    build_simulated_calibrations,
)
from wayfindinglib import Wayfinder
from wayfindinglib.drivers.guide_pulses import GUIDE_RATE_ARCSEC_PER_S
from wayfindinglib.models.equipment_and_site.focus_model import ApproachDirection, FocusModel
from wayfindinglib.models.equipment_and_site.guider_calibration import GuiderCalibration
from wayfindinglib.models.policy.delegation import (
    CapabilityDelegation,
    DelegationPolicy,
    DelegationState,
    ObservatoryCapability,
)
from wayfindinglib.test import monitor_mode_support as support


def _make_wayfinder(
    root: Path, monkeypatch: pytest.MonkeyPatch, library: Path | None = None, with_rig: bool = True
) -> Wayfinder:
    """Build a `Wayfinder` over a temporary library and a real-shaped policy.

    Parameters
    ----------
    root : `pathlib.Path`
        The stand-in simulator folder.
    monkeypatch : `pytest.MonkeyPatch`
        Points the settings file into `root`.
    library : `pathlib.Path`, optional
        The wayfinding library folder. Default: ``root / "wayfinding"``.
    with_rig : `bool`, optional
        Make one telescope and one camera active.

    Returns
    -------
    wayfinder : `Wayfinder`
        Its policy has one row, ``MOUNT_CONTROL`` ``DELEGATED``, and its
        drivers are recording stand-ins in ``wayfinder.recording``.
    """
    config_path = root / "astrometrics.config.toml"
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    config = AppConfiguration()
    config.update_config({"Wayfinding Library": {"path": str(library or root / "wayfinding")}})
    if with_rig:
        config.update_config({
            "Observatory.Telescope": {"models": "Rig A", "active_telescope": "Rig A"},
            "Observatory.Telescope.Rig A": {"focal_length_mm": "450.0", "focal_ratio": "6.0"},
            "Observatory.Camera": {"models": "CamA", "default_primary_camera": "CamA"},
            "Observatory.Camera.CamA": {
                "pixel_size_μm": "3.76",
                "sensor_width_px": "6248",
                "sensor_height_px": "4176",
            },
        })
    wayfinder = Wayfinder(config)
    wayfinder.recording = support.RecordingDrivers(wayfinder.observatory._context)
    policy = DelegationPolicy(
        id="default",
        capability_delegations=[
            CapabilityDelegation(
                capability=ObservatoryCapability.MOUNT_CONTROL, state=DelegationState.DELEGATED
            )
        ],
    )
    wayfinder.observatory._context.butler.put(policy, "delegation_policy", {"id": "default"})
    return wayfinder


def _take_command(wayfinder: Wayfinder, root: Path) -> object:
    """Do what the backend does when the simulator is up.

    Returns
    -------
    outcome : `SafetyModeResult`
        What `enter_controller_mode` reports.
    """
    record_simulated_calibrations(wayfinder, root)
    wayfinder.observatory.safety.set_mode("shadow", reason="simulator")
    return wayfinder.observatory.safety.set_mode("control", reason="simulator")


def test_a_simulated_start_makes_every_capability_authoritative(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the made-up records the same rules let every capability through."""
    wayfinder = _make_wayfinder(tmp_path, monkeypatch)

    outcome = _take_command(wayfinder, tmp_path)

    assert outcome.rejected == {}
    assert set(outcome.applied) == set(ObservatoryCapability)
    policy = wayfinder.observatory.get_status(parts=["safety"]).safety.delegation_policy
    assert all(policy.is_authoritative(capability) for capability in ObservatoryCapability)


def test_capture_focus_and_filter_commands_pass_the_safety_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refused while another program is in control, accepted after."""
    from wayfindinglib.observatory.control import hardware_operations

    wayfinder = _make_wayfinder(tmp_path, monkeypatch)
    context = wayfinder.observatory._context
    with pytest.raises(PermissionDeniedError, match="AUTOFOCUS"):
        wayfinder.observatory.imaging.move_focuser(10)
    wayfinder.observatory.safety.set_mode("shadow", reason="before")
    with pytest.raises(PermissionDeniedError, match="AUTOFOCUS"):
        wayfinder.observatory.imaging.move_focuser(10)

    _take_command(wayfinder, tmp_path)

    hardware_operations.require_authoritative(context, ObservatoryCapability.CAPTURE_ORCHESTRATION)
    wayfinder.observatory.imaging.move_focuser(10)
    wayfinder.observatory.imaging.set_filter("L")
    assert wayfinder.recording.commands_sent() != []


def test_the_guider_calibration_holds_the_simulators_own_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Angle 0 and the 0.5x sidereal guide rate, whatever the real runs say."""
    wayfinder = _make_wayfinder(tmp_path, monkeypatch)
    wayfinder.observatory._context.butler.put(
        GuiderCalibration(
            id="real-1",
            camera_id="Real Cam",
            telescope_id="Real Scope",
            arcsec_per_pixel=6.39,
            camera_angle_deg=12.0,
            ra_rate_arcsec_per_s=7.1,
            dec_rate_arcsec_per_s=6.2,
            calibrated_at=datetime(2026, 10, 3, tzinfo=UTC),
        ),
        "guider_calibration",
        {},
    )

    report = record_simulated_calibrations(wayfinder, tmp_path)

    calibration = wayfinder.observatory._context.active_guider_calibration()
    focus_model = wayfinder.observatory._context.active_focus_model()
    assert calibration.id == report.guider_calibration.id
    assert calibration.camera_angle_deg == pytest.approx(0.0)
    assert calibration.arcsec_per_pixel == pytest.approx(206.265 * 3.76 / 450.0, rel=1e-3)
    assert (
        calibration.ra_rate_arcsec_per_s
        == calibration.dec_rate_arcsec_per_s
        == GUIDE_RATE_ARCSEC_PER_S.default
        == SIMULATED_GUIDE_RATE_ARCSEC_PER_SEC
    )
    assert calibration.source_note.startswith("Simulator value, not the real camera's")
    assert focus_model.id == report.focus_model.id
    assert focus_model.source_note.startswith("Simulator: made-up focus model")
    assert focus_model.backlash_steps == 0
    assert report.focus_source == "simulator focuser defaults"


def test_the_newest_real_focus_model_is_copied(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A real focus model wins, renamed to the active equipment."""
    wayfinder = _make_wayfinder(tmp_path, monkeypatch)
    wayfinder.observatory._context.butler.put(
        FocusModel(
            id="real-focus",
            camera_id="Real Cam",
            telescope_id="Real Scope",
            backlash_steps=40,
            approach_direction=ApproachDirection.OUTWARD,
            thermal_coefficient_steps_per_c=-3.5,
            calibrated_at=datetime(2026, 10, 2, tzinfo=UTC),
        ),
        "focus_model",
        {},
    )

    report = record_simulated_calibrations(wayfinder, tmp_path)

    assert report.focus_model.backlash_steps == 40
    assert report.focus_model.camera_id == "CamA"
    assert report.focus_model.source_note == "Simulator: copied from real focus model of 2026-10-02."


def test_recording_twice_keeps_one_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A second start replaces the records rather than adding more."""
    wayfinder = _make_wayfinder(tmp_path, monkeypatch)

    record_simulated_calibrations(wayfinder, tmp_path)
    record_simulated_calibrations(wayfinder, tmp_path)

    butler = wayfinder.observatory._context.butler
    assert len(butler.get_all("guider_calibration")) == 1
    assert len(butler.get_all("focus_model")) == 1


def test_a_library_outside_the_simulator_folder_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing is recorded outside the simulator's own library."""
    root = tmp_path / "simulator"
    root.mkdir()
    elsewhere = tmp_path / "elsewhere"
    wayfinder = _make_wayfinder(tmp_path, monkeypatch, library=elsewhere)

    with pytest.raises(GuardError, match="not inside the simulator folder"):
        record_simulated_calibrations(wayfinder, root)

    butler = wayfinder.observatory._context.butler
    assert butler.get_all("guider_calibration") == []
    assert butler.get_all("focus_model") == []


def test_a_real_folder_is_refused_even_inside_the_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A library that is one of the real folders is refused."""
    wayfinder = _make_wayfinder(tmp_path, monkeypatch)

    with pytest.raises(GuardError, match="real folder"):
        record_simulated_calibrations(wayfinder, tmp_path, protected=[tmp_path / "wayfinding"])


def test_no_active_rig_is_a_configuration_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without an active telescope and camera there is nothing to calibrate."""
    wayfinder = _make_wayfinder(tmp_path, monkeypatch, with_rig=False)

    with pytest.raises(ConfigurationError):
        record_simulated_calibrations(wayfinder, tmp_path)


def test_building_the_records_saves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Working the values out leaves the library as it was."""
    wayfinder = _make_wayfinder(tmp_path, monkeypatch)
    build_simulated_calibrations(wayfinder, tmp_path)
    butler = wayfinder.observatory._context.butler
    assert butler.get_all("guider_calibration") == []
    assert butler.get_all("focus_model") == []


def test_the_fit_process_records_them_even_when_the_fit_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both records are saved; the exit code and the message name the fit."""
    import astrometricslib
    from simulator.fit import run

    def fail(*arguments: object, **options: object) -> None:
        """Fail like a fit without usable data.

        Raises
        ------
        ValueError
            Always.
        """
        raise ValueError("no nights")

    wayfinder = _make_wayfinder(tmp_path, monkeypatch)
    monkeypatch.setattr(astrometricslib, "get_configuration", lambda: wayfinder.config)
    monkeypatch.setattr("wayfindinglib.Wayfinder", lambda config: wayfinder)
    monkeypatch.setattr(run, "run_fit", fail)

    assert run.main(["--root", str(tmp_path), "--record-calibrations"]) == 1

    butler = wayfinder.observatory._context.butler
    assert len(butler.get_all("guider_calibration")) == len(butler.get_all("focus_model")) == 1
    printed = capsys.readouterr()
    report = json.loads(printed.out.strip().splitlines()[-1])
    assert report["guider_source"]
    assert report["focus_source"]
    assert "ValueError: no nights" in printed.err
