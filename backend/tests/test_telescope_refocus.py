"""Purpose: Test the refocus call and the temperature change in the status."""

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
