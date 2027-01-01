"""Purpose: Test how a simulated device drops out.

Description: The moment is found in folders of the test, and the park file is
a small one of the test. No INDI server is started; the faults run for real in
``test_integration_faults_live.py``.
"""

from pathlib import Path

import pytest

from simulator import device_dropout
from simulator.trouble import Trouble

PARK_DATA = (
    "<parkdata><device name='Other'><parkstatus>false</parkstatus></device>"
    "<device name='Mount'><parkstatus>false</parkstatus><axis1position>1</axis1position></device></parkdata>"
)


def test_only_a_picture_of_the_sky_starts_the_count(tmp_path: Path) -> None:
    """Flats, darks and the app's own plan files are none."""
    for name in ("Flat/Luminance/a.fits", "Dark/b.fits", ".astrometrics-plans/c.fits", "M_39/Light/d.txt"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).touch()
    assert not device_dropout.has_sky_picture(tmp_path)

    (tmp_path / "M_39/Light/d.fits").touch()

    assert device_dropout.has_sky_picture(tmp_path)


def test_only_the_mount_gets_an_old_park(tmp_path: Path) -> None:
    """Its place stays, and so do other devices."""
    park_file = tmp_path / "ParkData.xml"
    park_file.write_text(PARK_DATA, encoding="utf-8")

    device_dropout.write_old_park(park_file, "Mount")

    written = park_file.read_text(encoding="utf-8")
    assert written.index("<parkstatus>false") < written.index("<parkstatus>true")
    assert "<axis1position>1</axis1position>" in written
    with pytest.raises(ValueError, match="no park state of Nothing"):
        device_dropout.write_old_park(park_file, "Nothing")


def test_the_faults_are_off_until_they_are_named() -> None:
    """The mount's needs the real driver, the camera's does not."""
    assert (Trouble().guide_drop_s, Trouble().mount_drop_s) == (0.0, 0.0)
    assert Trouble.from_text("guide-drop=30").guide_drop_s == pytest.approx(30.0)
    assert not Trouble.from_text("guide-drop=30").needs_the_real_driver
    assert Trouble.from_text("mount-drop=90").needs_the_real_driver
