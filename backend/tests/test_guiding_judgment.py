"""Purpose: Tests of the one judgment of the guiding error."""

from types import SimpleNamespace

import pytest

from backend.services.observatory.guiding_judgment import judge_live, main_pixel_limit_arcsec


def _history(ra: float, dec: float, taken: float = 100.0) -> list[dict[str, float]]:
    """Build a history of one sample.

    Returns
    -------
    history : `list`
        The history.
    """
    return [{"time": taken, "rms_ra": ra, "rms_dec": dec}]


@pytest.mark.parametrize(("axis", "level"), [(1.3, "good"), (1.4, "high")])
def test_the_total_of_both_axes_is_judged(axis: float, level: str) -> None:
    """1.4 on each axis is 1.98 in total, above a 1.9 arcsecond pixel."""
    verdict = judge_live(_history(axis, axis), 1.9, now=101.0, state="guiding")
    assert verdict.guiding_rms_total == pytest.approx(axis * 2**0.5)
    assert verdict.guiding_level == level


def test_stale_missing_and_unknown_give_no_level() -> None:
    """An old sample, no sample or an unknown limit is not judged."""
    assert judge_live(_history(3.0, 3.0), 1.9, now=161.0, state="guiding").guiding_rms_total is None
    assert judge_live([], 1.9).guiding_level is None
    unknown = judge_live(_history(3.0, 3.0), None, now=101.0, state="guiding")
    assert unknown.guiding_level is None
    assert unknown.guiding_rms_total is not None


def test_the_limit_is_one_pixel_of_the_default_equipment() -> None:
    """Without equipment there is no limit."""
    library = SimpleNamespace(
        equipment=SimpleNamespace(get_default=lambda: SimpleNamespace(plate_scale_arcsec_per_px=1.9))
    )
    assert main_pixel_limit_arcsec(library) == pytest.approx(1.9)
    library.equipment.get_default = lambda: None
    assert main_pixel_limit_arcsec(library) is None


@pytest.mark.parametrize("state", [None, "calibrating", "settling", "lost"])
def test_nothing_is_judged_unless_the_guider_guides(state: str | None) -> None:
    """2026-12-24: 113 arcsec stayed on the screen of a parked telescope."""
    history = [{"time": 1000.0, "rms_ra": 80.0, "rms_dec": 80.0}]
    verdict = judge_live(history, 1.9, now=1001.0, state=state)
    assert (verdict.guiding_rms_total, verdict.guiding_level) == (None, None)
