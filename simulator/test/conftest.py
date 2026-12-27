"""Purpose: Test settings shared by the simulator's tests.

Description: The root test settings replace the ``astroquery`` package with a
stand-in so no test calls an outside service. The plate-solve driver, which
the live alignment test runs for real with Siril, also imports
``astroquery.exceptions``, so the stand-in needs that module as a real
exception class, as the other libraries' test settings give it.

The Sun is held down, so that no test depends on the hour it runs
(`sun_support`).

It also offers the fixtures of `telescope_support`, the simulated telescope
computer.
"""

import os
import sys
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from simulator.test.telescope_support import bus, telescope

__all__ = ["bus", "telescope"]

# No test opens the KStars of this computer, also not from a program it runs.
# The test of KStars itself allows it, for a home folder of its own.
os.environ["ASTROMETRICS_SIMULATOR_KSTARS"] = "off"
# The same mount on every computer. The tests of the real driver ask for it.
os.environ["ASTROMETRICS_SIMULATOR_MOUNT"] = "simulator"

if isinstance(sys.modules.get("astroquery"), MagicMock):
    stand_in = sys.modules["astroquery"]
    # Code catches astroquery's own TimeoutError, so the stand-in must be a
    # real exception class rather than a mock attribute.
    stand_in.exceptions.TimeoutError = type("TimeoutError", (Exception,), {})
    sys.modules.setdefault("astroquery.exceptions", stand_in.exceptions)


# A process that has used the telescope keeps it until it exits, so that no
# other program commands it meanwhile. One test file connects in this process
# and another in the INDI worker, which would be refused.
@pytest.fixture(scope="module", autouse=True)
def the_telescope_is_given_back() -> Iterator[None]:
    """Release the device locks this process took in a test file.

    Yields
    ------
    nothing : `None`
        While the file's tests run.
    """
    from wayfindinglib.drivers.indi import hardware_lock

    held = set(hardware_lock._held_devices)
    yield
    with hardware_lock._held_devices_guard:
        for path in set(hardware_lock._held_devices) - held:
            hardware_lock._held_devices.pop(path).__exit__(None, None, None)


# Not for the whole session: a run with other folders goes on to their tests.
@pytest.fixture(scope="module", autouse=True)
def sun_is_where_a_test_puts_it() -> Iterator[None]:
    """Hold the Sun down in this process and in the INDI worker.

    Yields
    ------
    nothing : `None`
        While the tests run.
    """
    from simulator.test import sun_support
    from wayfindinglib.drivers import indi_worker

    with pytest.MonkeyPatch.context() as patch:
        sun_support.use_made_up_sun(patch)
        patch.setattr(indi_worker, "_worker_main", sun_support.worker_with_made_up_sun)
        for module in ("execution.schedule_run", "planning.schedule_reading"):
            patch.setattr(f"wayfindinglib.observation.{module}.sun_is_up", lambda *_: False)
        yield
