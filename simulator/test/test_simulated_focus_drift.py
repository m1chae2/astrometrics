"""Purpose: Check the simulated focus drift without INDI.

A stand-in for the INDI properties records what the drift sets.
"""

import json
import math
from pathlib import Path

import pytest

from simulator import focus_drift
from simulator.device_settings import main_pixel_scale
from simulator.fit.results import SCHEMA_VERSION, fitted_focus_steps_per_c
from simulator.focus_drift import (
    POSITION,
    SEEING,
    TEMPERATURE,
    FocusDrift,
    FocusDriftSettings,
    focus_scale,
    speed_up_from,
)

#: The main camera's arcseconds per pixel: 3.76 micrometers at 405 mm.
PIXEL_SCALE = 1.915


class FakeIndi:
    """INDI elements held in a dict."""

    def __init__(self, seeing: str = "4.0") -> None:
        """Start with a seeing value."""
        self.values = {SEEING: seeing}
        self.reads: list[str] = []

    def get(self, name: str) -> str:
        """Read one element.

        Returns
        -------
        value : `str`
            The value, or empty.
        """
        self.reads.append(name)
        return self.values.get(name, "")

    def set(self, *settings: str) -> None:
        """Set elements given as ``name=value``."""
        self.values.update(setting.split("=", 1) for setting in settings)


def drawn_width(distance: float, seeing: float, maximum: int) -> float:
    """Give the width the camera simulator draws (``ccd_simulator.cpp``).

    Returns
    -------
    width : `float`
        Arcseconds.
    """
    return seeing + 0.5625 * (20 * distance / maximum) ** 2


def test_star_width_matches_the_recorded_curves_at_the_match_distance() -> None:
    """The simulator's parabola meets the real curve 100 steps out of focus."""
    maximum = focus_scale(4.0, PIXEL_SCALE)
    growth = 2 * focus_drift.HALF_FLUX_PIXELS_PER_STEP * PIXEL_SCALE
    assert drawn_width(100, 4.0, maximum) == pytest.approx(math.hypot(4.0, 100 * growth), rel=0.01)
    assert drawn_width(0, 4.0, maximum) == pytest.approx(4.0)
    assert drawn_width(40, 4.0, maximum) < drawn_width(80, 4.0, maximum)
    assert drawn_width(-80, 4.0, maximum) == drawn_width(80, 4.0, maximum)


def test_best_focus_falls_with_the_temperature() -> None:
    """Colder air moves best focus down by the slope, at the recorded rate."""
    settings = FocusDriftSettings(steps_per_c=6.0, pixel_scale_arcsec=PIXEL_SCALE)
    assert settings.temperature_c(3600) == pytest.approx(13.5)
    assert settings.best_position(13.5) == focus_drift.START_POSITION - 9
    assert settings.temperature_c(1e7) == focus_drift.START_TEMPERATURE_C - focus_drift.LARGEST_FALL_C


def test_drift_moves_the_focuser_only_at_the_start() -> None:
    """Later updates read the position and never set it."""
    indi, now = FakeIndi(), [100.0]
    drift = FocusDrift(FocusDriftSettings(6.0, PIXEL_SCALE, speed_up=20), indi.get, indi.set, lambda: now[0])
    assert drift.start()
    assert indi.values[POSITION] == str(focus_drift.START_POSITION)
    assert float(indi.values[TEMPERATURE]) == pytest.approx(15.0)
    indi.values[POSITION] = "29900"  # An autofocus moved the focuser.
    now[0] += 360.0  # Six minutes, twenty times as fast: 3 C.
    drift.update()
    assert indi.values[POSITION] == "29900"
    assert float(indi.values[TEMPERATURE]) == pytest.approx(12.0)
    assert indi.values["CCD Simulator.SIM_FOCUSING.SIM_FOCUS_POSITION"] == str(
        focus_drift.START_POSITION - 18
    )
    assert indi.reads[-1] == POSITION


def test_drift_does_not_start_without_a_seeing_value() -> None:
    """A camera simulator that does not answer is left as it is."""
    indi = FakeIndi(seeing="")
    drift = FocusDrift(FocusDriftSettings(6.0, PIXEL_SCALE), indi.get, indi.set)
    assert not drift.start()
    drift.update()
    assert POSITION not in indi.values


@pytest.mark.parametrize(("text", "speed"), [("20", 20.0), ("0", 0.0), ("-1", 1.0), ("fast", 1.0)])
def test_speed_up(text: str, speed: float) -> None:
    """Only a number of 0 or more changes the speed."""
    assert speed_up_from({focus_drift.SPEED_UP_VARIABLE: text}) == pytest.approx(speed)
    assert speed_up_from({}) == pytest.approx(1.0)


def test_main_pixel_scale() -> None:
    """The scale comes from the main camera and the telescope."""
    settings = {
        "Observatory.Camera": {"default_primary_camera": "main"},
        "Observatory.Camera.main": {"pixel_size_\u03bcm": 3.76},
        "Observatory.Telescope": {"focal_length_mm": 405},
    }
    assert main_pixel_scale(settings) == pytest.approx(PIXEL_SCALE, abs=0.001)
    assert main_pixel_scale({}) is None


def test_fitted_slope_is_read_from_the_results_file(tmp_path: Path) -> None:
    """The driver takes the slope the fit wrote, with its sign."""
    path = tmp_path / "fit_results.json"
    assert fitted_focus_steps_per_c(path) is None
    row = {"row": "focus_drift", "value": -5.5, "applied": False}
    path.write_text(json.dumps({"schema_version": SCHEMA_VERSION, "values": [row]}), encoding="utf-8")
    assert fitted_focus_steps_per_c(path) == pytest.approx(-5.5)


def test_spectroscopy_can_focus_higher_than_the_other_filters() -> None:
    """The fault ``filter-focus`` moves the best focus with the filter."""
    values = {
        "CCD Simulator.SIM_FOCUSING.SIM_SEEING": "2.5",
        "Filter Simulator.FILTER_NAME.FILTER_SLOT_NAME_1": "Spectroscopy",
        "Filter Simulator.FILTER_NAME.FILTER_SLOT_NAME_2": "Luminance",
    }
    written: dict[str, str] = {}
    settings = FocusDriftSettings(7.0, 2.0, 0.0, spectroscopy_steps=53.0)
    drift = FocusDrift(
        settings,
        lambda name: values.get(name, ""),
        lambda *texts: written.update(text.split("=") for text in texts),
    )
    best = {}
    for slot in ("2", "1"):
        values["Filter Simulator.FILTER_SLOT.FILTER_SLOT_VALUE"] = slot
        assert drift.start()
        best[slot] = int(written["CCD Simulator.SIM_FOCUSING.SIM_FOCUS_POSITION"])
    assert best["1"] - best["2"] == 53
