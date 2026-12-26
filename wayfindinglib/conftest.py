"""Setup tools for running the wayfindinglib tests.

The temporary library, database and settings file the tests use are made once
for the whole repository, in the root `conftest.py`. This file adds only what
the wayfindinglib tests need on top of them: fake connections to online
astronomy databases, and an empty camera cache before each test.
"""

import os
import sys
from unittest.mock import MagicMock

import pytest

# Set the testing flag immediately so any module loading later sees it
os.environ["ASTROMETRICS_TESTING"] = "1"
# A test must never reach a KStars that is open on this desktop.
os.environ.pop("DBUS_SESSION_BUS_ADDRESS", None)

# Mock astroquery if imported
mock_astroquery = MagicMock()
sys.modules.setdefault("astroquery", mock_astroquery)
sys.modules.setdefault("astroquery.simbad", mock_astroquery.simbad)
sys.modules.setdefault("astroquery.astrometry_net", mock_astroquery.astrometry_net)
# Code catches astroquery's own TimeoutError, so the stand-in must be a
# real exception class rather than a mock attribute.
mock_astroquery.exceptions.TimeoutError = type("TimeoutError", (Exception,), {})
sys.modules.setdefault("astroquery.exceptions", mock_astroquery.exceptions)


@pytest.fixture(autouse=True)
def night_at_any_hour(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hold the Sun down, so that no test depends on the hour it runs.

    A test about a start by day says for itself that the Sun is up.
    """
    # Named as text: only the API may import execution.
    for module in ("execution.schedule_run", "planning.schedule_reading"):
        monkeypatch.setattr(f"wayfindinglib.observation.{module}.sun_is_up", lambda *_: False)


@pytest.fixture(autouse=True)
def no_sun_near_the_mount(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hold the Sun down for the check of the mount's motions too.

    A test about the Sun puts it back, with a clock of its own.
    """
    from wayfindinglib.drivers.indi import motion_gate

    monkeypatch.setattr(motion_gate, "sun_direction", lambda *_: None)


@pytest.fixture(autouse=True)
def forget_camera_caches() -> None:
    """Empty the per-camera caches before each test.

    The caches are keyed by library folder, camera and data version. Tests
    that use stand-in libraries over an empty folder would otherwise share
    one entry.
    """
    from wayfindinglib.shared import library_inputs

    library_inputs._OBSERVATIONS_CACHE.invalidate()
    library_inputs._SKY_MODEL_CACHE.invalidate()
