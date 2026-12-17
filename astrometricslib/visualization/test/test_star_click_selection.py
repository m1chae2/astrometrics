"""Purpose: Unit tests for _wire_star_click_selection.

Description: Verifies the click-to-select wiring shared by every
interactive target-level plot (photometry, spectroscopy, the combined
dashboard) -- extracted so that behavior only needs testing once.
"""

from unittest.mock import MagicMock

import astropy.units as u
import matplotlib.pyplot as plt
import numpy as np
import pytest
from astropy.table import QTable
from matplotlib.backend_bases import MouseEvent

from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.visualization.helpers import _wire_star_click_selection
from astrometricslib.visualization.star_values import StarPixels
from astrometricslib.visualization.visualization_config import VisualizationConfig


def _pixels(centers: dict[str, tuple[float, float]]) -> StarPixels:
    """Build the pixel centers of some stars, as a stack's detections give.

    Parameters
    ----------
    centers : `dict` [`str`, `tuple` [`float`, `float`]]
        The center (column, row) of each star, by star id.

    Returns
    -------
    pixels : `StarPixels`
        The centers.
    """
    return StarPixels(
        QTable({
            "star_id": list(centers),
            "xcentroid": np.array([x for x, _ in centers.values()]) * u.pix,
            "ycentroid": np.array([y for _, y in centers.values()]) * u.pix,
        })
    )


def _click_at(fig, inaxes, xdata: float, ydata: float) -> None:  # ruff: ignore[missing-type-function-argument]
    """Fire a real button_press_event, with xdata/ydata forced to given values.

    A genuine `MouseEvent` is used (not a bare stand-in) because
    matplotlib's own default handlers are on the same callback
    registry and read fields -- `button`, `dblclick`, `canvas` -- a
    minimal fake object wouldn't have.
    """
    event = MouseEvent("button_press_event", fig.canvas, x=0, y=0)
    event.inaxes = inaxes
    event.xdata = xdata
    event.ydata = ydata
    fig.canvas.callbacks.process("button_press_event", event)


def test_click_near_a_star_selects_it_and_calls_on_select() -> None:
    """A click within a star's radius highlights it and reports its index."""
    fig, ax = plt.subplots()
    config = VisualizationConfig()
    stars = [StellarObject(id="A"), StellarObject(id="B")]
    pixels = _pixels({"A": (10.0, 10.0), "B": (50.0, 50.0)})
    patch0, patch1 = MagicMock(), MagicMock()
    on_select = MagicMock()

    _wire_star_click_selection(fig, ax, stars, pixels, [patch0, patch1], config, on_select)
    _click_at(fig, ax, 50.0, 50.0)

    on_select.assert_called_once_with(1)
    patch1.set_edgecolor.assert_called_with(config.active_color)
    patch0.set_edgecolor.assert_called_with(config.inactive_color)
    plt.close(fig)


def test_click_far_from_any_star_does_nothing() -> None:
    """A click outside every star's radius selects nothing."""
    fig, ax = plt.subplots()
    config = VisualizationConfig()
    patch0 = MagicMock()
    on_select = MagicMock()

    stars = [StellarObject(id="A")]
    _wire_star_click_selection(fig, ax, stars, _pixels({"A": (10.0, 10.0)}), [patch0], config, on_select)
    _click_at(fig, ax, 500.0, 500.0)

    on_select.assert_not_called()
    patch0.set_edgecolor.assert_not_called()
    plt.close(fig)


def test_click_outside_the_star_field_axis_is_ignored() -> None:
    """A click reported against a different axis (a side panel) is ignored."""
    fig, (ax, other_ax) = plt.subplots(1, 2)
    config = VisualizationConfig()
    on_select = MagicMock()

    stars = [StellarObject(id="A")]
    pixels = _pixels({"A": (10.0, 10.0)})
    _wire_star_click_selection(fig, ax, stars, pixels, [MagicMock()], config, on_select)
    _click_at(fig, other_ax, 10.0, 10.0)

    on_select.assert_not_called()
    plt.close(fig)


def test_a_star_without_a_detection_is_skipped_not_crashed() -> None:
    """A star the stack did not detect can't be clicked; nothing crashes."""
    fig, ax = plt.subplots()
    config = VisualizationConfig()
    stars = [StellarObject(id="A"), StellarObject(id="B")]
    pixels = _pixels({"B": (50.0, 50.0)})
    patch0, patch1 = None, MagicMock()
    on_select = MagicMock()

    _wire_star_click_selection(fig, ax, stars, pixels, [patch0, patch1], config, on_select)
    _click_at(fig, ax, 50.0, 50.0)

    on_select.assert_called_once_with(1)
    plt.close(fig)


def test_dragging_a_star_writes_its_new_center_to_the_detections() -> None:
    """Moving a star changes the stack's detections table, not a copy."""
    detections = QTable({
        "star_id": ["A", "B"],
        "xcentroid": np.array([10.0, 50.0]) * u.pix,
        "ycentroid": np.array([10.0, 50.0]) * u.pix,
    })
    pixels = StarPixels(detections)

    pixels.move("B", 55.5, 44.5)

    assert pixels.center("B") == pytest.approx((55.5, 44.5))
    assert detections["xcentroid"][1].to_value(u.pix) == pytest.approx(55.5)
    assert detections["ycentroid"][1].to_value(u.pix) == pytest.approx(44.5)
    assert detections["xcentroid"][0].to_value(u.pix) == pytest.approx(10.0)
