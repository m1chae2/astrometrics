"""Purpose: Test the brightness both light curve plots draw."""

from types import SimpleNamespace

import numpy as np
import pytest

from backend.services.data.brightness import brightness_values, zero_points_of_frames


def _curve(magnitudes: list[float], nights: list[str], saturated: list[bool] | None = None) -> dict:
    """Build the columns of a light curve.

    Returns
    -------
    curve : `dict`
        By column name.
    """
    return {
        "mag": np.array(magnitudes),
        "frame_path": [f"/lib/lights/M 13/Scope/Cam/{index}.fits" for index in range(len(magnitudes))],
        "session_id": nights,
        "saturated": saturated or [False] * len(magnitudes),
    }


def _frame(index: int, sensitivity: float | None) -> SimpleNamespace:
    """Build a picture with its stored sensitivity.

    Returns
    -------
    frame : `~types.SimpleNamespace`
        The path and the quality.
    """
    return SimpleNamespace(
        path=f"/lib/lights/M 13/Scope/Cam/{index}.fits",
        quality=SimpleNamespace(sensitivity_mag=sensitivity),
    )


def _zero_points(*sensitivities: float | None) -> dict:
    """Give the zero points of pictures from a camera of 2 electrons a unit.

    Returns
    -------
    zero_points : `dict`
        By file.
    """
    return zero_points_of_frames(
        [_frame(index, value) for index, value in enumerate(sensitivities)], lambda _frame: 2.0
    )


def test_zero_points_put_two_nights_on_one_scale() -> None:
    """The night's sky goes with the zero point."""
    curve = _curve([-7.88, -8.15, np.nan], ["one", "two", "two"])
    # 2.5 log10(2) = 0.7526 mag between electrons and camera units.
    zero_points = _zero_points(19.15 + 0.75257, 19.42 + 0.75257)

    values, kind = brightness_values(curve, zero_points)

    assert kind == "gaia_g"
    assert values[:2] == pytest.approx([11.27, 11.27])
    assert values[2] is None


def test_without_a_zero_point_each_night_is_shown_about_its_own_middle() -> None:
    """One missing zero point changes the whole star, and nights stay apart."""
    curve = _curve(
        [-7.9, -7.7, -8.1, -8.1, -6.0],
        ["one", "one", "two", "two", "two"],
        [False, False, False, False, True],
    )

    values, kind = brightness_values(curve, _zero_points(19.0, None))

    assert kind == "night_change"
    assert values == pytest.approx([-0.1, 0.1, 0.0, 0.0, 2.1])


def test_a_curve_with_no_magnitude_has_no_brightness() -> None:
    """Nothing is made up."""
    assert brightness_values(_curve([np.nan], ["one"]), {}) == ([], None)
