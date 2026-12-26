"""Purpose: Live test of the commands centering sends to a real INDI mount.

Description: Runs ``observatory.mount.slew(center=True)`` against the INDI
mount simulator, on an ``indiserver`` the test starts itself (see
`indi_server_support`). The camera frame and the plate solve are replaced by
a fixed solved position, so the test can check the mount commands and their
units: the sync must send the solved right ascension in hours, and the slew
back the target's. ``test_alignment_live.py`` runs the whole path with real
frames and a real solve.
"""

import time
from pathlib import Path
from unittest.mock import patch

import astropy.units as u
import pytest
from astropy.time import Time

from astrometricslib import AppConfiguration, SkyPosition
from astrometricslib.exceptions import HardwareError
from simulator.test import indi_server_support as support
from wayfindinglib import Wayfinder
from wayfindinglib.astronomy.coordinate_transforms import icrs_to_current_epoch
from wayfindinglib.drivers.indi.motion_gate import MotionGate
from wayfindinglib.observatory.control import centering

pytestmark = support.needs_indi_simulators


@pytest.mark.parametrize(
    ("target_east_deg", "solved_east_deg", "keeps_side"), [(45.0, 50.0, False), (-10.0, -13.0, True)]
)
def test_centering_syncs_the_mount_with_the_correct_units(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target_east_deg: float,
    solved_east_deg: float,
    keeps_side: bool,
) -> None:
    """A round outside the tolerance syncs and slews back, in hours.

    The solve is some degrees of right ascension away from the target, far
    outside the tolerance. One round only, so centering then gives up. The
    second target is 40 minutes past the meridian. The simulator always
    changes sides for it, so there the side the app reads is held at the old
    one, as from a mount that did not.
    """
    sidereal_deg = Time.now().sidereal_time("apparent", longitude=-105.0 * u.deg).deg
    target = SkyPosition(ra_deg=(sidereal_deg + target_east_deg) % 360.0, dec_deg=40.0)
    solved = SkyPosition(ra_deg=(sidereal_deg + solved_east_deg) % 360.0, dec_deg=41.0)
    monkeypatch.setattr(centering, "SETTLE_SECONDS", 0.0)
    monkeypatch.setattr(centering, "_capture_frame", lambda context, exposure_s: Path("frame.fits"))
    monkeypatch.setattr(centering, "_solve", lambda context, path: (solved.ra_deg, solved.dec_deg))

    with support.running_simulators(tmp_path, support.MOUNT_DRIVER) as port:
        config_path = support.write_settings(tmp_path, port)
        monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
        wayfinder = Wayfinder(AppConfiguration(), simulated=False)
        observatory = wayfinder.observatory
        try:
            observatory.safety.set_mode("shadow", reason="live test")
            observatory.safety.set_mode("control", reason="live test")
            observatory.equipment.connect()
            deadline = time.monotonic() + 20.0
            while observatory.get_status(parts=["mount"]).mount.connection_status != "Connected":
                assert time.monotonic() < deadline, "the mount simulator did not connect"
                time.sleep(0.5)
            support.set_property(
                port, f"{support.MOUNT_DEVICE}.GEOGRAPHIC_COORD.LAT;LONG;ELEV=40.0;255.0;1500"
            )
            time.sleep(1.0)
            session = observatory._context.driver
            # From where the simulator starts the way down could dip.
            declinations = (support.NEAR_POLE_DEC, 40.0) if keeps_side else (support.NEAR_POLE_DEC,)
            for declination in declinations:
                observatory.mount.slew(SkyPosition(ra_deg=(sidereal_deg + 45.0) % 360.0, dec_deg=declination))
                time.sleep(1.0)
                while session.is_mount_slewing():
                    time.sleep(0.5)
            if keeps_side:
                monkeypatch.setattr(MotionGate, "_pier_side", lambda self, device_name: "WEST")
            with (
                patch.object(session, "sync_coordinates", wraps=session.sync_coordinates) as sync,
                patch.object(session, "slew", wraps=session.slew) as slew,
                pytest.raises(HardwareError, match="did not reach"),
            ):
                observatory.mount.slew(target, center=True, max_iterations=1)

            now = Time.now()
            solved_ra_deg, solved_dec_deg = icrs_to_current_epoch(solved.ra_deg, solved.dec_deg, now)
            target_ra_deg, target_dec_deg = icrs_to_current_epoch(target.ra_deg, target.dec_deg, now)
            sync.assert_called_once_with(
                pytest.approx(solved_ra_deg / 15.0, abs=1e-4), pytest.approx(solved_dec_deg, abs=1e-3)
            )
            assert slew.call_count == 2
            slew.assert_called_with(
                pytest.approx(target_ra_deg / 15.0, abs=1e-4),
                pytest.approx(target_dec_deg, abs=1e-3),
                solar_filter=False,
                track_mode="SIDEREAL",
            )
            time.sleep(1.0)
            while session.is_mount_slewing():
                time.sleep(0.5)
            status = observatory.get_status(parts=["mount"]).mount
            assert status.ra_deg == pytest.approx(target.ra_deg, abs=0.05)
            assert status.dec_deg == pytest.approx(target.dec_deg, abs=0.05)
        finally:
            session = observatory._context.driver
            session.close_callbacks()
            session.disconnectServer()
            wayfinder.close()
            time.sleep(0.3)
