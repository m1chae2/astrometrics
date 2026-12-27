"""Purpose: Unit tests for the guider calibration check.

Description: The rates follow the observatory's real logs: a mount that moves
about 7.4 arcseconds per second in declination, and the wrong calibrations of
2026-10-03.
"""

import math

import pytest

from wayfindinglib.models.session.guiding_run import GuidingRunSummary
from wayfindinglib.observatory.performance.guiding.guider_calibration_check import find_bad_calibrations


def _run(index: int, dec_rate: float, ra_rate: float | None = None, dec: float = 30.0) -> GuidingRunSummary:
    """Build a run; the RA speed defaults to a good one for the declination.

    Returns
    -------
    run : `GuidingRunSummary`
        The run, started `index` hours after the first.
    """
    return GuidingRunSummary(
        id=f"log#{index}",
        sessionId="2026-10-03",
        sourceFileName="log",
        writtenByEkos=True,
        startedAt=3600.0 * index,
        focalLengthMm=121.05,
        pixelScaleArcsecPerPx=6.39,
        raRateArcsecPerS=8.25 * math.cos(math.radians(dec)) if ra_rate is None else ra_rate,
        decRateArcsecPerS=dec_rate,
        declinationDeg=dec,
    )


def _history(count: int = 3) -> list[GuidingRunSummary]:
    """Build good earlier calibrations, each a little different.

    Returns
    -------
    runs : `list` [`GuidingRunSummary`]
        One run for each calibration.
    """
    return [_run(index, 7.2 + 0.15 * index) for index in range(count)]


def test_a_good_calibration_is_accepted() -> None:
    """A speed close to the usual one is not refused."""
    assert find_bad_calibrations([*_history(), _run(3, 6.3)]) == []


def test_an_impossible_calibration_is_refused_without_history() -> None:
    """A speed above the sidereal rate is refused on the first run."""
    (bad,) = find_bad_calibrations([_run(0, 908.6, ra_rate=446.0)])
    assert "above the sidereal rate" in bad.problem


def test_a_possible_but_wrong_declination_speed_is_refused_once() -> None:
    """Runs that reuse one wrong calibration give one refusal."""
    wrong = [_run(3, 2.77), _run(4, 2.77, dec=34.6)]
    (bad,) = find_bad_calibrations([*_history(), *wrong])
    assert "2.77 arcsec/s, usually 7.35" in bad.problem
    assert [run.id for run in bad.runs] == ["log#3", "log#4"]


def test_a_wrong_right_ascension_speed_is_refused_below_the_pole_limit() -> None:
    """RA is compared after dividing by the cosine of the declination."""
    (bad,) = find_bad_calibrations([*_history(), _run(3, 7.35, ra_rate=3.0, dec=30.0)])
    assert "RA guide speed" in bad.problem
    assert find_bad_calibrations([*_history(), _run(3, 7.35, ra_rate=3.9, dec=61.7)]) == []


@pytest.mark.parametrize("dec", [60.0, 75.0])
def test_right_ascension_is_not_judged_near_the_pole(dec: float) -> None:
    """From 60 degrees only the declination speed is judged."""
    assert find_bad_calibrations([*_history(), _run(3, 7.35, ra_rate=9.0, dec=dec)]) == []


def test_too_few_earlier_calibrations_give_no_verdict() -> None:
    """With two earlier calibrations there is no usual speed."""
    assert find_bad_calibrations([*_history(2), _run(2, 2.77)]) == []


def test_axes_that_disagree_do_not_set_the_usual_speed() -> None:
    """Early wrong calibrations are left out of the usual speed."""
    wrong = [_run(0, 3.0), _run(1, 3.5), _run(2, 4.0)]
    assert find_bad_calibrations([*wrong, _run(3, 7.35)]) == []
