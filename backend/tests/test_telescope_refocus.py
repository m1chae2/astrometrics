"""Purpose: Test the refocus call and the temperature change in the status."""

import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.services.observatory.telescope_service import TelescopeService, _LibraryFocus


def test_a_refocus_is_the_library_call() -> None:
    """The service asks the library and answers when it has finished."""
    wayfinder = MagicMock()

    assert TelescopeService.refocus(SimpleNamespace(wayfinder=wayfinder)) is True

    wayfinder.observatory.imaging.refocus.assert_called_once_with()


@pytest.mark.parametrize("change", [-2.5, None])
def test_the_change_keeps_its_sign_or_is_unknown(change: float | None) -> None:
    """A number or nothing."""
    imaging = SimpleNamespace(temperature_change_since_focus_c=change)

    assert _LibraryFocus.temperature_change_c(imaging) == (None if change is None else pytest.approx(change))


def test_the_status_does_not_wait_for_the_limits() -> None:
    """They come from every night, which takes seconds while frames are new."""
    may_end = threading.Event()

    def slow() -> SimpleNamespace:
        """Take as long as the test wants.

        Returns
        -------
        limits : `SimpleNamespace`
            The limit of one filter.
        """
        assert may_end.wait(10.0)
        return SimpleNamespace(refocus_interval_c={"Luminance": 1.5})

    service = TelescopeService.__new__(TelescopeService)
    service.wayfinder = MagicMock()
    service.wayfinder.observatory.performance.get_limits.side_effect = slow
    service._refocus_limits = None
    service._refocus_limits_reading = threading.Lock()

    assert service._refocus_limit_c("L") is None
    assert service._refocus_limit_c("L") is None
    may_end.set()
    deadline = time.monotonic() + 5.0
    while service._refocus_limit_c("L") is None:
        assert time.monotonic() < deadline
        time.sleep(0.01)

    assert service._refocus_limit_c("L") == pytest.approx(1.5)
    service.wayfinder.observatory.performance.get_limits.assert_called_once_with()
