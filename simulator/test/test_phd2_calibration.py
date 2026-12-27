"""Purpose: Test keeping and restoring PHD2's calibration.

Description: Checks `simulator.phd2_calibration` with a profile written the
way PHD2 2.6 writes it, taken from a simulator run. No program is started.
"""

from pathlib import Path

import pytest

from simulator import phd2_launch
from simulator.phd2_calibration import (
    KEPT_FILE_NAME,
    PIER_EAST,
    PIER_WEST,
    keep_finished_calibration,
    pier_side_at,
    restorable_calibration_lines,
)

#: The calibration lines of a PHD2 profile after a calibration at 3.16
#: arcsec/s (some keys left out).
CALIBRATION_LINES = [
    "timestamp=Thu 24 Dec 2026 06:31:22 PM MST",
    "xAngle=3.10743",
    "yAngle=-1.53006",
    "xRate=0.000413948",
    "yRate=0.000506713",
    "binning=1",
    "declination=0.636197",
    "pierSide=0",
    "focal_length=121",
    "ra_guide_rate=0.00228333",
    "dec_guide_rate=0.00190000",
    "ra_steps={0.0 0.0}, {-2.2 0.4}",
]
#: The equipment the lines were measured on: the speeds above in arcsec/s.
EQUIPMENT = {
    "guide_focal_length_mm": 121.05,
    "guide_pixel_size_um": 3.75,
    "ra_guide_rate_arcsec_per_s": 8.22,
    "dec_guide_rate_arcsec_per_s": 6.84,
    "camera": phd2_launch.GUIDE_CAMERA_DEVICE,
    "mount": phd2_launch.MOUNT_DEVICE,
    "pier_side": PIER_EAST,
}


def _write_profile(home: Path, root: Path, lines: list[str] | None) -> None:
    """Write a profile with these calibration lines."""
    phd2_launch.write_profile(home, root, 2, 7624, None, 121.05, 3.75, 8.22, 36.46, lines)


def test_a_finished_calibration_is_kept_and_written_back(tmp_path: Path) -> None:
    """The lines come back unchanged, and PHD2 is told to load them."""
    home = tmp_path / "home"
    _write_profile(home, tmp_path, CALIBRATION_LINES)
    keep_finished_calibration(home, tmp_path)
    lines = restorable_calibration_lines(tmp_path, **EQUIPMENT)
    assert lines == CALIBRATION_LINES
    _write_profile(home, tmp_path, lines)
    text = (home / phd2_launch.config_file_name(2)).read_text(encoding="utf-8")
    assert "AutoLoadCalibration=1\n" in text
    assert "[profile/1/scope/calibration]\n" + "\n".join(CALIBRATION_LINES) in text


def test_a_profile_without_a_calibration_keeps_the_earlier_one(tmp_path: Path) -> None:
    """A session that never finished a calibration loses nothing."""
    home = tmp_path / "home"
    _write_profile(home, tmp_path, CALIBRATION_LINES)
    keep_finished_calibration(home, tmp_path)
    _write_profile(home, tmp_path, None)
    keep_finished_calibration(home, tmp_path)
    assert restorable_calibration_lines(tmp_path, **EQUIPMENT) == CALIBRATION_LINES


@pytest.mark.parametrize(
    "change",
    [
        {"guide_focal_length_mm": 300.0},
        {"guide_pixel_size_um": 2.9},
        {"ra_guide_rate_arcsec_per_s": 3.17},
        {"dec_guide_rate_arcsec_per_s": 7.52},
        {"camera": "Other camera"},
        {"mount": "Other mount"},
    ],
)
def test_changed_equipment_means_calibrating_again(tmp_path: Path, change: dict) -> None:
    """Any of the things a calibration is valid for must still match."""
    home = tmp_path / "home"
    _write_profile(home, tmp_path, CALIBRATION_LINES)
    keep_finished_calibration(home, tmp_path)
    assert restorable_calibration_lines(tmp_path, **{**EQUIPMENT, **change}) is None


def test_nothing_is_restored_without_a_kept_calibration(tmp_path: Path) -> None:
    """A first start, or a damaged file, calibrates."""
    assert restorable_calibration_lines(tmp_path, **EQUIPMENT) is None
    (tmp_path / KEPT_FILE_NAME).write_text("not json", encoding="utf-8")
    assert restorable_calibration_lines(tmp_path, **EQUIPMENT) is None


def test_a_calibration_is_given_back_only_on_its_side_of_the_pier(tmp_path: Path) -> None:
    """Each side keeps its own, and the other side's is never used."""
    home = tmp_path / "home"
    _write_profile(home, tmp_path, CALIBRATION_LINES)
    keep_finished_calibration(home, tmp_path)
    west = {**EQUIPMENT, "pier_side": PIER_WEST}
    assert restorable_calibration_lines(tmp_path, **west) is None
    west_lines = ["pierSide=1" if line == "pierSide=0" else line for line in CALIBRATION_LINES]
    _write_profile(home, tmp_path, west_lines)
    keep_finished_calibration(home, tmp_path)
    assert restorable_calibration_lines(tmp_path, **west) == west_lines
    assert restorable_calibration_lines(tmp_path, **EQUIPMENT) == CALIBRATION_LINES


@pytest.mark.parametrize(
    ("ra_hours", "side"), [(16.7, PIER_EAST), (9.9, PIER_WEST), (2.0, PIER_EAST), (4.0, PIER_WEST)]
)
def test_the_side_of_the_pier_follows_the_hour_angle(ra_hours: float, side: int) -> None:
    """West of the meridian the mount is on the east side of the pier."""
    assert pier_side_at(ra_hours, 3.0) == side


def test_a_calibration_from_before_the_picture_turned_is_dropped(tmp_path: Path) -> None:
    """PHD2 got it at the last start, so its profile holds it too."""
    home = tmp_path / "home"
    home.mkdir()
    _write_profile(home, tmp_path, CALIBRATION_LINES)
    keep_finished_calibration(home, tmp_path)
    kept = tmp_path / KEPT_FILE_NAME
    kept.write_text(kept.read_text(encoding="utf-8").replace('"picture_turns": true,', ""), encoding="utf-8")

    keep_finished_calibration(home, tmp_path)
    assert restorable_calibration_lines(tmp_path, **EQUIPMENT) is None

    new = ["timestamp=Sun 27 Dec 2026 06:31:22 PM MST", *CALIBRATION_LINES[1:]]
    _write_profile(home, tmp_path, new)
    keep_finished_calibration(home, tmp_path)
    assert restorable_calibration_lines(tmp_path, **EQUIPMENT) == new
