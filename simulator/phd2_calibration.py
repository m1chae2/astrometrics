"""Purpose: Keep PHD2's calibrations, and give one back at the next start.

Description: A calibration takes PHD2 some minutes: it pulses the mount and
watches the guide star move. PHD2 writes a finished calibration into its
profile, and with its "auto restore calibration" option it loads it again
when the equipment connects. The launcher writes a new profile at every
start, so this module first copies the finished calibration out of the old
profile into ``phd2_calibration.json`` in the simulator's folder.

One calibration is kept for each side of the pier, and only the one made on
the side where the session starts is written back. PHD2 turns a calibration
over for the other side. With the real mount's driver that is right. With
INDI's telescope simulator it is not: on 2026-12-24 a calibration made with
the pier west, given back with it east, drove the Dec error to 113 arcsec at
once. One made before the picture turned with the side of the pier
(`simulator.mount_driver.tell_cameras`) is dropped. It is also written back
only while it still describes the simulated equipment: the same guide focal
length, pixel size, binning, mount guide speeds, camera angle and camera and
mount names. PHD2 itself corrects it for the declination. Its lines are copied
unchanged, so no key is made up here; the keys read to compare
are the ones ``Mount::LoadCalibrationDetails`` reads (``src/mount.cpp``).
"""

import json
import math
import os
from pathlib import Path
from typing import Any

from simulator.simulated_calibration import SIMULATED_CAMERA_ANGLE_DEG

__all__ = [
    "KEPT_FILE_NAME",
    "PIER_EAST",
    "PIER_WEST",
    "keep_finished_calibration",
    "pier_side_at",
    "restorable_calibration_lines",
]

#: The file name, inside the simulator's folder.
KEPT_FILE_NAME = "phd2_calibration.json"
#: PHD2's numbers for the side of the pier (``pierSide``).
PIER_EAST = 0
PIER_WEST = 1
#: The profile section PHD2 keeps the mount's calibration in.
CALIBRATION_SECTION = "profile/1/scope/calibration"
#: PHD2's settings files in its home folder, one for each instance number.
PROFILE_PATTERN = ".PHDGuidingV2*"
#: PHD2 writes guide speeds in degrees per second.
ARCSEC_PER_DEGREE = 3600.0
#: How far a guide speed may differ from the one the calibration was made at.
#: PHD2 raises an alert above 5 percent; INDI and PHD2 round the speed by less
#: than 1 percent.
GUIDE_RATE_TOLERANCE = 0.03


def _sections(text: str) -> dict[str, list[str]]:
    """Split a PHD2 settings file into its sections' lines.

    Returns
    -------
    sections : `dict` [`str`, `list` [`str`]]
        The ``key=value`` lines of each section, unchanged.
    """
    sections: dict[str, list[str]] = {}
    current = ""
    for line in text.splitlines():
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1]
        elif "=" in line:
            sections.setdefault(current, []).append(line)
    return sections


def _values(sections: dict[str, list[str]], name: str) -> dict[str, str]:
    """Give one section's keys and values.

    Returns
    -------
    values : `dict` [`str`, `str`]
        Empty when the file has no such section.
    """
    return dict(line.split("=", 1) for line in sections.get(name, []))


def _record(text: str) -> dict[str, Any] | None:
    """Read a finished calibration, and what it is valid for, from a profile.

    Returns
    -------
    record : `dict` or `None`
        `None` when the profile holds no complete calibration.
    """
    sections = _sections(text)
    calibration = _values(sections, CALIBRATION_SECTION)
    indi = _values(sections, "profile/1/indi")
    try:
        if not calibration["timestamp"]:
            return None
        float(calibration["xRate"])
        float(calibration["yRate"])
        return {
            "focal_length_mm": int(_values(sections, "profile/1/frame")["focalLength"]),
            "pixel_size_um": float(_values(sections, "profile/1/camera")["pixelsize"]),
            "binning": int(calibration["binning"]),
            "pier_side": int(calibration["pierSide"]),
            "ra_guide_rate_arcsec_per_s": float(calibration["ra_guide_rate"]) * ARCSEC_PER_DEGREE,
            "dec_guide_rate_arcsec_per_s": float(calibration["dec_guide_rate"]) * ARCSEC_PER_DEGREE,
            "camera_angle_deg": SIMULATED_CAMERA_ANGLE_DEG,
            "picture_turns": True,
            "camera": indi["INDIcam"],
            "mount": indi["INDImount"],
            "lines": sections[CALIBRATION_SECTION],
        }
    except KeyError, ValueError:
        return None


def pier_side_at(ra_hours: float, meridian_ra_hours: float) -> int:
    """Give the side of the pier a mount tracking a position is on.

    Parameters
    ----------
    ra_hours : `float`
        The position's right ascension.
    meridian_ra_hours : `float`
        The right ascension on the meridian now (the local sidereal time).

    Returns
    -------
    pier_side : `int`
        `PIER_EAST` for a position west of the meridian, else `PIER_WEST`.
    """
    hour_angle = (meridian_ra_hours - ra_hours) % 24.0
    return PIER_EAST if hour_angle < 12.0 else PIER_WEST


def _read_kept(root: Path) -> dict[str, dict[str, Any]]:
    """Read the kept calibrations.

    Returns
    -------
    records : `dict` [`str`, `dict`]
        One record for each side of the pier that has one, by PHD2's number
        as text. Empty when there is no readable file.
    """
    try:
        sides = json.loads((root / KEPT_FILE_NAME).read_text(encoding="utf-8"))["sides"]
        return {side: record for side, record in sides.items() if isinstance(record, dict)}
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        return {}


def keep_finished_calibration(home: Path, root: Path) -> None:
    """Save the newest calibration found in PHD2's profiles.

    Call it before a new profile is written. It replaces the kept one of the
    same side of the pier, unless that one is newer. A profile without a
    finished calibration leaves the kept ones as they are.

    Parameters
    ----------
    home : `pathlib.Path`
        PHD2's ``HOME`` folder.
    root : `pathlib.Path`
        The simulator's folder.
    """
    profiles = sorted(home.glob(PROFILE_PATTERN), key=lambda path: path.stat().st_mtime, reverse=True)
    for path in profiles:
        record = _record(path.read_text(encoding="utf-8", errors="replace"))
        if record is None:
            continue
        record["profile_modified"] = path.stat().st_mtime
        sides = _read_kept(root)
        side = str(record["pier_side"])
        before = sides.get(side, {})
        if not before.get("picture_turns") and before.get("lines", [])[:1] == record["lines"][:1]:
            # PHD2 was given this one, from before the picture turned.
            return
        if record["profile_modified"] >= sides.get(side, {}).get("profile_modified", 0.0):
            sides[side] = record
            temporary = root / f".{KEPT_FILE_NAME}.writing"
            temporary.write_text(json.dumps({"sides": sides}, indent=2), encoding="utf-8")
            os.replace(temporary, root / KEPT_FILE_NAME)
        return


def restorable_calibration_lines(
    root: Path,
    guide_focal_length_mm: float,
    guide_pixel_size_um: float,
    ra_guide_rate_arcsec_per_s: float,
    dec_guide_rate_arcsec_per_s: float,
    camera: str,
    mount: str,
    pier_side: int,
) -> list[str] | None:
    """Give the kept calibration, if it fits the equipment and the pier side.

    Parameters
    ----------
    root : `pathlib.Path`
        The simulator's folder.
    guide_focal_length_mm, guide_pixel_size_um : `float`
        The guide scope and the guide camera's pixel size.
    ra_guide_rate_arcsec_per_s, dec_guide_rate_arcsec_per_s : `float`
        The simulated mount's guide speeds.
    camera, mount : `str`
        The INDI names of the guide camera and the mount.
    pier_side : `int`
        `PIER_EAST` or `PIER_WEST`: the side the session starts on.

    Returns
    -------
    lines : `list` [`str`] or `None`
        The calibration section's lines, or `None` when nothing is kept for
        this side or something it was made with has changed.
    """
    kept = _read_kept(root).get(str(pier_side))
    if kept is None:
        return None
    try:
        same = (
            kept["focal_length_mm"] == round(guide_focal_length_mm)
            and math.isclose(kept["pixel_size_um"], guide_pixel_size_um, rel_tol=1e-3)
            # The simulator's profile never bins the guide camera.
            and kept["binning"] == 1
            and kept["camera_angle_deg"] == SIMULATED_CAMERA_ANGLE_DEG
            and kept.get("picture_turns") is True
            and (kept["camera"], kept["mount"]) == (camera, mount)
            and all(
                math.isclose(kept[f"{axis}_guide_rate_arcsec_per_s"], rate, rel_tol=GUIDE_RATE_TOLERANCE)
                for axis, rate in (("ra", ra_guide_rate_arcsec_per_s), ("dec", dec_guide_rate_arcsec_per_s))
            )
        )
        return list(kept["lines"]) if same else None
    except KeyError, TypeError:
        return None
