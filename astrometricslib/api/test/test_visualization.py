"""Purpose: Delegation tests for the `Visualization` sub-API.

Description: Each method is a thin wrapper that hands the work to one owner
in `pipelines.shared.image_conversions` or the `visualization` package. The
drawing code has its own tests. These tests check the hand-off: each method
reaches its owner with the catalog storage and its arguments, the result
comes back unchanged, and a stack chart refuses anything but a stack.
"""

from unittest.mock import MagicMock

import pytest

from astrometricslib.api.visualization import Visualization
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.target import Stack, Target
from astrometricslib.pipelines.shared import image_conversions
from astrometricslib.visualization import focus_plots, helpers, image_display, sky_placement

STACK = Stack(target_id="M13", stacked_image="/fake.fits")
"""The stack the charts are given."""


def _make_visualization() -> Visualization:
    """Build a `Visualization` over mock settings and storage.

    Returns
    -------
    visualization : `Visualization`
        The sub-API under test.
    """
    return Visualization(MagicMock(), MagicMock())


def test_render_delegates_to_its_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify `render` passes its arguments and result through."""
    visualization = _make_visualization()
    owner = MagicMock(return_value="picture")
    monkeypatch.setattr(image_conversions, "render_image", owner)

    result = visualization.render("/fake.fits", stretch=False, brightness=(1.0, 2.0), max_dimensions=500)

    assert result == "picture"
    owner.assert_called_once_with(
        "/fake.fits", stretch=False, brightness=(1.0, 2.0), crop=None, max_dimensions=500
    )


def test_plot_image_delegates_with_the_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify the figure owner gets the catalog storage for the star names."""
    visualization = _make_visualization()
    owner = MagicMock(return_value="figure")
    monkeypatch.setattr(image_display, "plot_image", owner)

    # A stack is drawn from its file.
    assert visualization.plot_image(STACK, overlays=["stars"], crop=(5, 5, 10)) == "figure"
    owner.assert_called_once_with(
        "/fake.fits",
        storage=visualization._storage,
        overlays=["stars"],
        crop=(5, 5, 10),
        stretch=True,
        brightness=None,
    )


@pytest.mark.parametrize(
    ("method", "owner_name", "takes_star"),
    [
        ("plot_target", "plot_target_dashboard", True),
        ("plot_photometry", "plot_target_photometry", True),
        ("plot_spectroscopy", "plot_target_spectroscopy", True),
        ("plot_astrometry", "plot_astrometry", False),
    ],
)
def test_charts_delegate_with_the_storage(
    monkeypatch: pytest.MonkeyPatch, method: str, owner_name: str, takes_star: bool
) -> None:
    """Verify each chart reaches its owner with the storage."""
    subject = Target(id="M13") if method == "plot_target" else STACK
    star = StellarObject(id="a")
    visualization = _make_visualization()
    owner = MagicMock(return_value="figure")
    monkeypatch.setattr(helpers, owner_name, owner)

    options = {"star": star} if takes_star else {}
    assert getattr(visualization, method)(subject, **options) == "figure"
    passed = {"selected_star": star} if takes_star else {}
    owner.assert_called_once_with(subject, visualization._storage, **passed)


@pytest.mark.parametrize(
    "method", ["plot_photometry", "plot_spectroscopy", "plot_astrometry", "plot_asteroids"]
)
def test_a_stack_chart_takes_only_a_stack(method: str) -> None:
    """A target or a path does not say which stack is meant."""
    draw = getattr(_make_visualization(), method)
    for wrong in (Target(id="M13"), "/fake/stack.fits"):
        with pytest.raises(InvalidArgumentError, match="Pass the stack itself"):
            draw(wrong)


def test_the_one_panel_star_charts_delegate(monkeypatch: pytest.MonkeyPatch) -> None:
    """The light curve and the spectrum each have a chart of their own."""
    star = StellarObject(id="a")
    monkeypatch.setattr(helpers, "plot_stellar_photometry", lambda subject: ("light curve", subject))
    monkeypatch.setattr(helpers, "plot_stellar_spectroscopy", lambda subject: ("spectrum", subject))
    visualization = _make_visualization()
    assert visualization.plot_light_curve(star) == ("light curve", star)
    assert visualization.plot_spectrum(star) == ("spectrum", star)


def test_star_focus_and_asteroid_charts_delegate(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify the star, focus and asteroid charts reach their owners."""
    target = Target(id="M13")
    star = StellarObject(id="a")
    visualization = _make_visualization()
    stellar = MagicMock(return_value="star figure")
    focus = MagicMock(return_value="focus figure")
    asteroids = MagicMock(return_value="asteroid figure")
    monkeypatch.setattr(helpers, "plot_stellar_analysis", stellar)
    monkeypatch.setattr(focus_plots, "plot_focus_vs_temperature", focus)
    monkeypatch.setattr(helpers, "plot_asteroid_detection", asteroids)

    assert visualization.plot_star(star) == "star figure"
    assert visualization.plot_focus(target) == "focus figure"
    assert visualization.plot_asteroids(STACK) == "asteroid figure"
    stellar.assert_called_once_with(star)
    focus.assert_called_once_with(target)
    asteroids.assert_called_once_with(STACK)


def test_get_sky_picture_delegates_to_its_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify the sky placement owner gets the target."""
    target = Target(id="M13")
    owner = MagicMock(return_value=None)
    monkeypatch.setattr(sky_placement, "get_sky_picture", owner)

    assert _make_visualization().get_sky_picture(target) is None
    owner.assert_called_once_with(target)
