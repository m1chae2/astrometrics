"""Purpose: A Sun that the live tests place themselves.

Description: The app refuses to point near the Sun by day, so a live test
would pass or fail with the hour and the season. Here the Sun is down, unless
a test writes a place for it into the file that ``MADE_UP_SUN`` names.

The check runs in the worker process that holds the INDI client. A patch in
the test's own process does not reach it, so `worker_with_made_up_sun` stands
in for the worker's main function: it patches there, then runs the real one.
"""

import os
from pathlib import Path
from typing import Any

import pytest
from astropy.time import Time

from wayfindinglib.astronomy import sun_zone
from wayfindinglib.astronomy.coordinate_transforms import earth_location, hour_angle_deg
from wayfindinglib.drivers import indi_worker
from wayfindinglib.drivers.indi import motion_gate

__all__ = ["SUN_FILE_VARIABLE", "place_sun", "worker_with_made_up_sun"]

SUN_FILE_VARIABLE = "MADE_UP_SUN"


def made_up_sun_direction(site: dict[str, float], moment: Any) -> tuple[float, float] | None:
    """Stand in for `sun_zone.sun_direction`.

    Returns
    -------
    direction : `tuple` [`float`, `float`] or `None`
        Hour angle in hours and declination, of the place a test wrote down.
        `None`, for a Sun that is down, without one.
    """
    path = os.environ.get(SUN_FILE_VARIABLE)
    text = Path(path).read_text(encoding="utf-8") if path and Path(path).exists() else ""
    if not text:
        return None
    ra_hours, dec_deg = (float(word) for word in text.split())
    location = earth_location(site["latitude"], site["longitude"], site["elevation"])
    return hour_angle_deg(ra_hours * 15.0, location, Time(moment)) / 15.0, dec_deg


def place_sun(path: Path, ra_hours: float, dec_deg: float) -> None:
    """Put the Sun up at a place in the sky.

    Parameters
    ----------
    path : `~pathlib.Path`
        The file that ``MADE_UP_SUN`` names.
    ra_hours, dec_deg : `float`
        Right ascension and declination of the date.
    """
    path.write_text(f"{ra_hours} {dec_deg}", encoding="utf-8")


def use_made_up_sun(patch: pytest.MonkeyPatch) -> None:
    """Patch the check of the mount in this process.

    Parameters
    ----------
    patch : `pytest.MonkeyPatch`
        Undoes it later.
    """
    patch.setattr(sun_zone, "sun_direction", made_up_sun_direction)
    patch.setattr(motion_gate, "sun_direction", made_up_sun_direction)
    # A test moves the Sun, and the next command has to see it.
    patch.setattr(motion_gate, "_SUN_CACHE_SECONDS", 0.0)


def worker_with_made_up_sun(*arguments: Any) -> None:
    """Run the INDI worker with the made-up Sun.

    Parameters
    ----------
    *arguments : `Any`
        As for the worker's own main function.
    """
    use_made_up_sun(pytest.MonkeyPatch())
    indi_worker._worker_main(*arguments)
