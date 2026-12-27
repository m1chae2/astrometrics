"""Purpose: Tests of the two calls that slew the telescope.

Description: Both apps send them. They pass on whether the user confirmed a
solar filter, and they know the Sun, the Moon and the planets by name.
"""

from unittest.mock import MagicMock

import pytest

from astrometricslib import Target
from astrometricslib.exceptions import InvalidArgumentError, NotFoundError
from backend.services.observatory.telescope_service import TelescopeService


@pytest.fixture
def service() -> TelescopeService:
    """Build a service with a stand-in library and an empty target list.

    Returns
    -------
    service : `TelescopeService`
        The service, without its background work.
    """
    service = TelescopeService.__new__(TelescopeService)
    service.wayfinder = MagicMock()
    service.wayfinder.astrometrics.targets.get.return_value = None
    return service


@pytest.mark.parametrize("options", [{}, {"solar_filter_attached": True}])
def test_both_calls_pass_the_confirmation_on(service: TelescopeService, options: dict[str, bool]) -> None:
    """Without a word about the filter it counts as not attached."""
    slew = service.wayfinder.observatory.mount.slew
    expected = {"solar_filter_attached": bool(options)}
    assert service.slew_coordinates(6.0, 23.4, **options) is True
    assert slew.call_args.kwargs == expected
    service.wayfinder.astrometrics.targets.get.return_value = target = Target(id="M 57")
    assert service.slew_target("M 57", **options) is True
    assert slew.call_args.args == (target,)
    assert slew.call_args.kwargs == expected


def test_the_sun_need_not_be_in_the_library(service: TelescopeService) -> None:
    """The library works out where it is."""
    assert service.slew_target("Sun", solar_filter_attached=True) is True
    (target,) = service.wayfinder.observatory.mount.slew.call_args.args
    assert target.id == "Sun"


def test_an_unknown_name_is_not_found(service: TelescopeService) -> None:
    """The library has no position for it."""
    service.wayfinder.observatory.mount.slew.side_effect = InvalidArgumentError("no coordinates")
    with pytest.raises(NotFoundError, match="Nope"):
        service.slew_target("Nope")
