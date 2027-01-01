"""Purpose: Live test of the simulated telescope with the real mount's driver.

Description: Starts the stand-ins in a temporary world, as the launcher does:
the driver on simulated motors, the simulated cameras and the real PHD2. The
fault ``dec-home`` is on, so the picture of the main camera must be shifted.
The play of the gears is off.
PHD2 then calibrates by pulsing the real driver, and guides. It does so with
the same calibration on the other side of the pier, where the picture is
upside down.
"""

import math
import time
from pathlib import Path

import pytest

from simulator import mount_driver, observatory, phd2_launch
from simulator.fit.measurements import meridian_ra_degrees
from simulator.guiding_operator import GUIDING, run_guiding_step
from simulator.settings import simulator_config_text
from simulator.test import indi_server_support as support
from simulator.trouble import PERFECT_MOUNT, TROUBLE_VARIABLE
from wayfindinglib.drivers import PHD2Client
from wayfindinglib.drivers.phd2.phd2_events import parse_guide_step_event

pytestmark = [
    support.needs_indi_simulators,
    pytest.mark.skipif(
        phd2_launch.find_phd2() is None
        or phd2_launch.display_prefix() is None
        or not observatory.star_catalog_installed(),
        reason="PHD2, a display or the star catalog is missing.",
    ),
]


GUIDE_OPTICS = """
["Observatory.GuideScope"]
active_guide_scope = "Guide"

["Observatory.GuideScope.Guide"]
focal_length_mm = "121.05"
aperture_mm = "32"

["Observatory.Camera.Guide"]
name = "Guide"
"pixel_size_\u03bcm" = "3.75"
sensor_width_px = "1280"
sensor_height_px = "960"
"""
"""The guide scope and camera of the real telescope."""


def guiding_error(client: PHD2Client, seconds: float) -> tuple[float, float]:
    """Follow the guiding for a while.

    Returns
    -------
    ra, dec : `tuple` [`float`, `float`]
        The root mean square error of each axis in arcseconds.
    """
    errors = []
    end = time.time() + seconds
    for event in client.events():
        sample = parse_guide_step_event(event, 6.39)
        if sample is not None:
            errors.append((sample.dra, sample.ddec))
        if time.time() > end:
            break
    assert len(errors) >= 5
    ra, dec = (math.sqrt(sum(error[axis] ** 2 for error in errors) / len(errors)) for axis in (0, 1))
    print(f"{len(errors)} guide steps, RMS RA {ra:.2f}, Dec {dec:.2f} arcsec")
    return ra, dec


def test_phd2_guides_the_real_driver_and_the_picture_is_shifted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All devices know the mount by its real name."""
    monkeypatch.setenv(mount_driver.MOUNT_VARIABLE, "real")
    # No play: the test judges the guiding of a mount that follows its motors.
    monkeypatch.setenv(TROUBLE_VARIABLE, f"dec-home=2,{PERFECT_MOUNT}")
    if observatory.unavailable_reason(include_overlay=False) is not None:
        pytest.skip(observatory.unavailable_reason(include_overlay=False))
    if reason := mount_driver.prepare(tmp_path, tmp_path / "driver"):
        pytest.skip(reason)
    instance = phd2_launch.choose_instance()
    assert instance is not None
    root, indi_port, phd2_port = (
        tmp_path / "world",
        observatory.choose_free_port(),
        phd2_launch.event_port(instance),
    )
    root.mkdir()
    settings = simulator_config_text(root, indi_port, phd2_port).replace(
        'default_primary_camera = "ZWO ASI533MM Pro"\n',
        'default_primary_camera = "ZWO ASI533MM Pro"\ndefault_guide_camera = "Guide"\n',
    )
    (root / "astrometrics.config.toml").write_text(settings + GUIDE_OPTICS, encoding="utf-8")
    world = observatory.SimulatedObservatory(
        root,
        observatory.SimulationKind.SIMULATED_SKY,
        indi_port,
        phd2_port,
        guider=observatory.GuiderKind.PHD2,
        capture_by_app=True,
    )
    # Two hours before the meridian, so that it is up at any time of day.
    world.start_ra_hours = (meridian_ra_degrees(time.time(), -105.0) / 15.0 + 2.0) % 24.0
    try:
        world.start()
        world.wait_ready(120.0)
        assert world.notes == []
        for camera in ("CCD Simulator", "Guide Simulator"):
            name = f"{camera}.ACTIVE_DEVICES.ACTIVE_TELESCOPE"
            assert support.read_property(world.indi_port, name) == mount_driver.REAL_MOUNT
        assert world.phd2 is not None

        outcome = run_guiding_step(world.phd2)

        print(f"guiding step: {outcome}")
        assert outcome.status == GUIDING, outcome.detail
        shift = float(
            support.read_property(world.indi_port, "CCD Simulator.SIM_POINTING_OFFSET.SIM_OFFSET_DE")
        )
        assert abs(shift) == pytest.approx(2.0, abs=0.01)
        client = PHD2Client(host="127.0.0.1", port=world.phd2.event_port)
        # It was 10 while PHD2 corrected twice; see `phd2_launch.FRAME_GAP_MS`.
        assert max(guiding_error(client, 40.0)) < 3.0

        with client.open_session() as session:
            session.stop_capture()
            before = session.call("get_calibration_data", ["Mount"])
        west = f"{mount_driver.REAL_MOUNT}.TELESCOPE_PIER_SIDE.PIER_WEST"
        assert support.read_property(world.indi_port, west) == "On"
        place = f"{mount_driver.REAL_MOUNT}.EQUATORIAL_EOD_COORD.RA;DEC"
        hours = (meridian_ra_degrees(time.time(), -105.0) / 15.0 - 2.0) % 24.0
        support.set_property(world.indi_port, f"{place}={hours};{world.start_dec_degrees}")
        time.sleep(5.0)
        tracks = f"{mount_driver.REAL_MOUNT}.TELESCOPE_TRACK_STATE.TRACK_ON"
        end = time.time() + 90.0
        while support.read_property(world.indi_port, tracks) != "On" and time.time() < end:
            time.sleep(1.0)
        assert support.read_property(world.indi_port, west) == "Off"
        time.sleep(3.0)

        outcome = run_guiding_step(world.phd2)

        assert outcome.status == GUIDING, outcome.detail
        with client.open_session() as session:
            after = session.call("get_calibration_data", ["Mount"])
        print("calibration", before, "->", after)
        assert (after["xAngle"] - before["xAngle"]) % 360.0 == pytest.approx(180.0, abs=0.2), "not kept"
        assert max(guiding_error(client, 60.0)) < 3.0
    finally:
        world.stop()
