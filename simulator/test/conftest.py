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

import sys
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from simulator.test.telescope_support import bus, telescope

__all__ = ["bus", "telescope"]

if isinstance(sys.modules.get("astroquery"), MagicMock):
    stand_in = sys.modules["astroquery"]
    # Code catches astroquery's own TimeoutError, so the stand-in must be a
    # real exception class rather than a mock attribute.
    stand_in.exceptions.TimeoutError = type("TimeoutError", (Exception,), {})
    sys.modules.setdefault("astroquery.exceptions", stand_in.exceptions)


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
