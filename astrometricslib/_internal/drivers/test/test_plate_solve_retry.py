"""Purpose: Tests that the online plate solver is asked once.

Description: A dropped connection, a failed job or an unreachable service
gives no solution, and nothing is uploaded again. Each run counts its own
uploads. No test uses the network.
"""

from typing import Never

import pytest
from astropy.io import fits
from astroquery.exceptions import RemoteServiceError

from astrometricslib._internal.drivers.astrometry_net_client import _solve_once, bind_plate_solve_attempts
from astrometricslib.foundation.run_tally import RunTally


@pytest.mark.parametrize(
    "error",
    [
        ConnectionError("Remote end closed connection"),
        RuntimeError("could not solve field"),
        RemoteServiceError("The service is not currently reachable"),
    ],
)
def test_a_failed_solve_is_tried_once_and_gives_no_solution(error: Exception) -> None:
    """Whatever failed, nothing is uploaded a second time."""
    attempts = []

    def solve_call() -> Never:
        attempts.append(1)
        raise error

    assert _solve_once(solve_call, description="Online image solve") is None
    assert len(attempts) == 1


def test_a_solution_is_given_back() -> None:
    """The header the service returns is the answer."""
    header = fits.Header()

    assert _solve_once(lambda: header, description="Online image solve") is header


def test_each_upload_is_counted_in_the_runs_own_tally() -> None:
    """Each run keeps its own total."""
    first, second = RunTally(), RunTally()

    _solve_once(fits.Header, description="not counted")
    with bind_plate_solve_attempts(first):
        _solve_once(fits.Header, description="one upload")
    with bind_plate_solve_attempts(second):
        _solve_once(fits.Header, description="one upload")
        _solve_once(fits.Header, description="another image")

    assert (first.total, second.total) == (pytest.approx(1), pytest.approx(2))
