"""Purpose: Live test of the play and the short park on the real driver.

Description: The real mount's driver runs on simulated motors, with INDI's
guide camera simulator and the driver that adds to the mount. The guide
camera's pictures show whether the sky stands where the telescope points. The
app's script that takes up the play runs here against the same driver, with
the real INDI tools.
"""

import math
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from astropy.time import Time

from simulator import mount_extras, observatory, trouble
from simulator.motor_controller import PARK_DEC_STEPS, STEPS_PER_TURN, read_hidden_steps
from simulator.mount_driver import REAL_MOUNT, hidden_steps_file
from simulator.mount_pointing import MountPointing
from simulator.test import indi_server_support as support
from wayfindinglib.drivers.ekos.play_files import write_take_up_script

pytestmark = [
    support.needs_indi_simulators,
    pytest.mark.skipif(not observatory.star_catalog_installed(), reason="the star catalog is not installed"),
]

GUIDE = "Guide Simulator"
SITE_LONGITUDE_DEG = -105.0
DEC_DEG = 30.0
ARCSEC_PER_PIXEL = 206.265 * 3.75 / 121.0
"""The guide camera behind the guide scope of the real telescope."""


def set_value(port: int, name: str, value: str) -> None:
    """Set a property of the world."""
    support.set_property(port, f"{name}={value}")


def write_if_there(port: int, setting: str) -> bool:
    """Set a property, as the simulator's driver does.

    Returns
    -------
    is_known : `bool`
        `False` when no device has it: there is no main camera here.
    """
    support.refuse_guarded_port(port)
    command = ["indi_setprop", "-h", "127.0.0.1", "-p", str(port), setting]
    return subprocess.run(command, capture_output=True, check=False, timeout=20).returncode == 0


def wait_for_slew(port: int, look: Callable[[], object] = lambda: None) -> None:
    """Wait until the mount has arrived, looking at it on the way."""
    end = time.time() + 120.0
    time.sleep(0.5)
    while support.read_property(port, f"{REAL_MOUNT}.EQUATORIAL_EOD_COORD._STATE") == "Busy":
        assert time.time() < end, "the slew did not end"
        look()
        time.sleep(0.2)


def start_tracking(port: int, hour_angle: float) -> float:
    """Slew to a place and track there.

    Returns
    -------
    ra_hours : `float`
        The right ascension asked for.
    """
    sidereal = Time.now().sidereal_time("apparent", longitude=SITE_LONGITUDE_DEG).hour
    ra_hours = (sidereal - hour_angle) % 24.0
    set_value(port, f"{REAL_MOUNT}.ON_COORD_SET.TRACK", "On")
    set_value(port, f"{REAL_MOUNT}.EQUATORIAL_EOD_COORD.RA;DEC", f"{ra_hours};{DEC_DEG}")
    wait_for_slew(port)
    return ra_hours


def read_many(port: int, names: list[str]) -> dict[str, str]:
    """Read several elements, as the simulator's driver does.

    Returns
    -------
    values : `dict` [`str`, `str`]
        By name.
    """
    return {name: support.read_property(port, name) for name in names}


def picture(port: int, folder: Path) -> np.ndarray:
    """Take one guide picture.

    Returns
    -------
    pixels : `numpy.ndarray`
        The picture.
    """
    before = set(folder.glob("guide_*.fits"))
    set_value(port, f"{GUIDE}.CCD_EXPOSURE.CCD_EXPOSURE_VALUE", "1")
    end = time.time() + 30.0
    while not (new := set(folder.glob("guide_*.fits")) - before):
        assert time.time() < end, "no picture came"
        time.sleep(0.2)
    time.sleep(0.3)
    return fits.getdata(new.pop(), memmap=False).astype(float)


def shift_pixels(first: np.ndarray, second: np.ndarray) -> tuple[int, int]:
    """Find how far the stars moved between two pictures.

    Returns
    -------
    x, y : `int`
        In pixels.
    """
    first, second = (np.clip(image - np.median(image), 0, None) for image in (first, second))
    match = np.fft.irfft2(np.fft.rfft2(second) * np.conj(np.fft.rfft2(first)), s=first.shape)
    y, x = np.unravel_index(np.argmax(match), match.shape)
    height, width = first.shape
    return int((x + width // 2) % width - width // 2), int((y + height // 2) % height - height // 2)


def test_the_guide_camera_sees_the_telescope_stand_still(tmp_path: Path) -> None:
    """After a slew east the stars slide, and the mount's report does not."""
    extras = tmp_path / "extras"
    mount_extras.write_program(extras, sys.executable, REAL_MOUNT)
    with support.running_real_mount(tmp_path, ("indi_simulator_guide", str(extras)), (GUIDE,)) as port:
        set_value(port, f"{GUIDE}.CONNECTION.CONNECT", "On")
        time.sleep(1.0)
        size = f"{GUIDE}.SIMULATOR_SETTINGS.SIM_XRES;SIM_YRES;SIM_XSIZE;SIM_YSIZE"
        set_value(port, size, "1280;960;3.75;3.75")
        set_value(port, f"{GUIDE}.SCOPE_INFO.FOCAL_LENGTH;APERTURE", "121;32")
        set_value(port, f"{GUIDE}.UPLOAD_MODE.UPLOAD_LOCAL", "On")
        set_value(port, f"{GUIDE}.UPLOAD_SETTINGS.UPLOAD_DIR;UPLOAD_PREFIX", f"{tmp_path}/;guide_XXX")
        ra_hours = start_tracking(port, hour_angle=3.0)
        later = [0.0]
        pointing = MountPointing(
            lambda names: read_many(port, names),
            lambda setting: write_if_there(port, setting),
            clock=lambda: time.monotonic() + later[0],
        )
        pointing.check()

        # 3 degrees east: more than the play.
        set_value(port, f"{REAL_MOUNT}.EQUATORIAL_EOD_COORD.RA;DEC", f"{(ra_hours + 0.2) % 24.0};{DEC_DEG}")
        wait_for_slew(port, pointing.check)
        pointing.check()
        time.sleep(1.0)
        pointing.check()
        first = picture(port, tmp_path)
        report = support.read_property(port, f"{REAL_MOUNT}.EQUATORIAL_EOD_COORD.RA")
        gap = pointing.play.ra_gap_steps
        assert gap == pytest.approx(0.5 / 360.0 * STEPS_PER_TURN["1"], rel=0.01)

        # Past the longest time the telescope goes along with the motor.
        later[0] = 200.0
        pointing.check()
        end = time.time() + 12.0
        while time.time() < end:
            pointing.check()
            time.sleep(0.25)
        second = picture(port, tmp_path)

        slid_arcsec = (gap - pointing.play.ra_gap_steps) / STEPS_PER_TURN["1"] * 360.0 * 3600.0
        expected = slid_arcsec * math.cos(math.radians(DEC_DEG)) / ARCSEC_PER_PIXEL
        x, y = shift_pixels(first, second)
        assert expected > 15.0
        assert abs(x) == pytest.approx(expected, abs=3.0)
        assert abs(y) <= 2
        now = support.read_property(port, f"{REAL_MOUNT}.EQUATORIAL_EOD_COORD.RA")
        assert float(now) == pytest.approx(float(report), abs=1e-4)  # hours: it stands still


def test_the_take_up_script_closes_the_gap_on_the_real_driver(tmp_path: Path) -> None:
    """After a slew east the telescope follows at once, and no report moves."""
    extras = tmp_path / "extras"
    mount_extras.write_program(extras, sys.executable, REAL_MOUNT)
    folder = tmp_path / "takeup"
    folder.mkdir()
    script, text = next(iter(write_take_up_script(str(folder)).items()))
    Path(script).write_text(text)
    with support.running_real_mount(tmp_path, ("indi_simulator_guide", str(extras)), (GUIDE,)) as port:
        set_value(port, f"{GUIDE}.CONNECTION.CONNECT", "On")
        time.sleep(1.0)
        size = f"{GUIDE}.SIMULATOR_SETTINGS.SIM_XRES;SIM_YRES;SIM_XSIZE;SIM_YSIZE"
        set_value(port, size, "1280;960;3.75;3.75")
        set_value(port, f"{GUIDE}.SCOPE_INFO.FOCAL_LENGTH;APERTURE", "121;32")
        set_value(port, f"{GUIDE}.UPLOAD_MODE.UPLOAD_LOCAL", "On")
        set_value(port, f"{GUIDE}.UPLOAD_SETTINGS.UPLOAD_DIR;UPLOAD_PREFIX", f"{tmp_path}/;guide_XXX")
        ra_hours = start_tracking(port, hour_angle=3.0)
        later = [0.0]
        pointing = MountPointing(
            lambda names: read_many(port, names),
            lambda setting: write_if_there(port, setting),
            clock=lambda: time.monotonic() + later[0],
            hidden=lambda: read_hidden_steps(hidden_steps_file(tmp_path)),
        )
        pointing.check()
        rate = f"{REAL_MOUNT}.TELESCOPE_SLEW_RATE"
        set_value(port, f"{rate}.SLEW_MAX", "On")

        # The script follows the slew, as it does for the app's centering.
        command = [shutil.which("sh"), script, "center", "30", "10", str(port), "tok"]
        running = subprocess.Popen(command)
        try:
            time.sleep(6.0)
            set_value(
                port, f"{REAL_MOUNT}.EQUATORIAL_EOD_COORD.RA;DEC", f"{(ra_hours + 0.2) % 24.0};{DEC_DEG}"
            )
            wait_for_slew(port, pointing.check)
            pointing.check()
            time.sleep(2.0)
            pointing.check()
            play = 0.5 / 360.0 * STEPS_PER_TURN["1"]
            assert pointing.play.ra_gap_steps == pytest.approx(play, rel=0.01)
            report = float(support.read_property(port, f"{REAL_MOUNT}.EQUATORIAL_EOD_COORD.RA"))

            (folder / "take-up-go").write_text("tok")
            end = time.time() + 60.0
            while running.poll() is None:
                assert time.time() < end, "the script did not end"
                pointing.check()
                time.sleep(0.25)
        finally:
            running.terminate()
            running.wait(timeout=20)
        pointing.check()
        log = (folder / "take-up.log").read_text()

        assert (folder / "take-up-done").read_text() == "tok taken 30.0\n", log
        assert read_hidden_steps(hidden_steps_file(tmp_path)) == (pytest.approx(play, rel=0.01), 0.0)
        assert pointing.play.ra_gap_steps == pytest.approx(0.0, abs=50)
        now = float(support.read_property(port, f"{REAL_MOUNT}.EQUATORIAL_EOD_COORD.RA"))
        # Hours. Tracking stands for a second or two of the take-up, which
        # the report follows; the 0.033 hours the motor turned do not show.
        assert now == pytest.approx(report, abs=1e-3)
        # Everything is left as it was.
        assert support.read_property(port, f"{rate}.SLEW_MAX") == "On"
        assert support.read_property(port, f"{REAL_MOUNT}.USEBACKLASH.USEBACKLASHRA") == "Off"
        assert support.read_property(port, f"{REAL_MOUNT}.TELESCOPE_MOTION_WE.MOTION_EAST") == "Off"
        assert not list(folder.glob("take-up.*.stream"))

        # Past the longest time the telescope goes along with the motor.
        later[0] = 200.0
        first = picture(port, tmp_path)
        end = time.time() + 12.0
        while time.time() < end:
            pointing.check()
            time.sleep(0.25)
        x, y = shift_pixels(first, picture(port, tmp_path))
        assert abs(x) <= 2
        assert abs(y) <= 2


def test_a_short_park_says_parked_away_from_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The fault of 29 December 2026, with the real driver's park."""
    monkeypatch.setenv(trouble.TROUBLE_VARIABLE, "park-short=29")
    with support.running_real_mount(tmp_path) as port:
        start_tracking(port, hour_angle=3.0)

        set_value(port, f"{REAL_MOUNT}.TELESCOPE_PARK.PARK", "On")

        parked = f"{REAL_MOUNT}.TELESCOPE_PARK._STATE"
        end = time.time() + 120.0
        time.sleep(1.0)
        while support.read_property(port, parked) == "Busy":
            assert time.time() < end, "the park did not end"
            time.sleep(0.5)
        time.sleep(2.0)
        assert support.read_property(port, f"{REAL_MOUNT}.TELESCOPE_PARK.PARK") == "On"
        steps = float(support.read_property(port, f"{REAL_MOUNT}.CURRENTSTEPPERS.DEStepsCurrent"))
        away = abs(steps - PARK_DEC_STEPS) / STEPS_PER_TURN["2"] * 360.0
        assert away == pytest.approx(29.0, abs=0.1)
