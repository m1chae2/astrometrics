"""Purpose: Test which filters you can plan with."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from astrometricslib import FilterType
from astrometricslib.exceptions import HardwareError
from backend.services.observatory.filter_service import FilterService


def _service(names: list[str] | None, typed: str = "L, SPEC") -> FilterService:
    """Build the service over a wheel that names these slots.

    Returns
    -------
    service : `FilterService`
        The service.
    """
    observatory = MagicMock()
    observatory.get_status.return_value = SimpleNamespace(imaging=SimpleNamespace(filter_names=names))
    config = SimpleNamespace(app_config=MagicMock())
    config.app_config.get.return_value = typed
    return FilterService(observatory, config)


def test_the_wheels_names_become_the_apps() -> None:
    """A clear slot is never Luminance, and an unknown name is not offered."""
    service = _service(["Luminance", "Clear", "H_Alpha", "LPR", "SPEC"])

    assert service.get_available_filters() == [FilterType.L, FilterType.Ha, FilterType.SPEC]


def test_a_wheel_never_read_gives_the_typed_list() -> None:
    """Nothing changes until the telescope has been on once."""
    assert _service(None).get_available_filters() == [FilterType.L, FilterType.SPEC]


def test_a_telescope_that_cannot_be_asked_gives_the_typed_list() -> None:
    """Being off is not an error."""
    service = _service(None)
    service._observatory.get_status.side_effect = HardwareError("off")

    assert service.get_available_filters() == [FilterType.L, FilterType.SPEC]
