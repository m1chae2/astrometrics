"""Tests for `AppSelectionService`, the latest pick in Image Processing."""

import pytest

from backend.services.infrastructure.app_selection_service import AppSelectionService


def test_selection_starts_empty_and_follows_the_latest_pick() -> None:
    """The service holds the latest pick; a bad kind is stored as nothing."""
    service = AppSelectionService()
    assert service.current().target is None and service.current().star is None

    service.set_selection(
        target="M 31",
        path="/library/M_31/stack.fits",
        kind="stack",
        star={"id": "HD 3651", "name": "Vega", "ra": 279.23, "dec": 38.78, "x": 10.5, "y": 20.25},
    )
    picked = service.get_selection()
    assert picked["target"] == "M 31" and picked["kind"] == "stack"
    assert picked["star"]["name"] == "Vega" and picked["star"]["x"] == pytest.approx(10.5)

    service.set_selection(target="M 33", kind="unknown")
    assert service.current().kind is None and service.current().star is None


def test_set_selection_returns_plain_data() -> None:
    """The RPC reply is plain data the app can read."""
    stored = AppSelectionService().set_selection(target=" ", path="/a.fits", kind="frame", star={"x": 1})
    assert stored["target"] is None and stored["path"] == "/a.fits" and stored["kind"] == "frame"
    assert stored["star"] is None and stored["set_at"]
