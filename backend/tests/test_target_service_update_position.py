"""Purpose: Unit tests for TargetService.update_target.

Description: The service turns the app's names and position texts into the
library's and calls ``targets.update``, which saves the target and trusts a
typed-in position (it clears the flag that marks a position as a guess taken
from a frame center; the library's own tests check that). A field the target
does not have is left out, as the app has always been allowed to send one.
"""

from unittest.mock import MagicMock

import pytest
from astropy.coordinates import SkyCoord

from astrometricslib import Target
from astrometricslib.exceptions import InvalidArgumentError
from backend.services.coordinate_text import format_position
from backend.services.data.target_service import TargetService


def _service_with(target: Target | None) -> TargetService:
    """Build a TargetService whose library holds only `target`.

    Parameters
    ----------
    target : `Target` or `None`
        The only target the fake library knows, or `None` for none.

    Returns
    -------
    service : `TargetService`
        A service with a mocked library.
    """
    service = TargetService.__new__(TargetService)
    service.astrometrics = MagicMock()
    service.astrometrics.targets.get.return_value = target
    service.astrometrics.targets.update.side_effect = lambda record, **changes: record.model_copy(
        update=changes
    )
    service.astrometrics.observatories.configurations.query.return_value = []
    return service


def test_the_update_goes_to_the_library() -> None:
    """A new right ascension keeps the declination the target has."""
    target = Target(
        id="M 57", sky=SkyCoord("18 55 54.17", "+32 37 45.85", unit=("hourangle", "deg")), sky_unverified=True
    )
    service = _service_with(target)

    result = service.update_target("M 57", {"ra": "18 53 35.08"})

    (changed,), changes = service.astrometrics.targets.update.call_args
    assert changed is target and set(changes) == {"sky"}
    assert result is not None and (result.ra, result.dec) == ("18 53 35.08", "+32 37 45.85")


def test_the_position_the_app_was_given_is_not_a_change() -> None:
    """Sending the shown texts back does not round the stored position."""
    target = Target(id="M 57", sky=SkyCoord(283.3961666, 33.0291751, unit="deg"), sky_unverified=True)
    service = _service_with(target)
    ra, dec = format_position(target.sky)

    service.update_target("M 57", {"id": "M 57", "ra": ra, "dec": dec})

    service.astrometrics.targets.update.assert_called_once_with(target, id="M 57")


def test_a_position_that_cannot_be_read_is_refused() -> None:
    """Text that is not an angle, or half a position, changes nothing."""
    service = _service_with(Target(id="M 57"))
    for updates in ({"ra": "nowhere", "dec": "+32 0 0"}, {"ra": "18 53 35.08"}):
        with pytest.raises(InvalidArgumentError):
            service.update_target("M 57", updates)
    service.astrometrics.targets.update.assert_not_called()


def test_fields_a_target_lacks_are_left_out() -> None:
    """An unknown field is dropped before the library sees the change."""
    target = Target(id="M 57")
    service = _service_with(target)

    service.update_target("M 57", {"common_name": "Ring Nebula", "colour": "green"})

    service.astrometrics.targets.update.assert_called_once_with(target, name="Ring Nebula")


def test_an_unknown_target_gives_none() -> None:
    """A target that is not there is not updated."""
    service = _service_with(None)

    assert service.update_target("M 99", {"common_name": "x"}) is None
    service.astrometrics.targets.update.assert_not_called()
