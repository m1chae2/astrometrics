"""Purpose: Test what a typed target name means, before a target is made."""

from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib.arguments import Page
from astrometricslib.exceptions import InvalidArgumentError
from backend.services.data.target_service import TargetService


def _service(place: Any = None, near: str | None = None, known: str | None = None) -> TargetService:
    """Build the service over a stand-in that can only be read.

    Returns
    -------
    service : `TargetService`
        With one way to know a name.
    """
    targets = SimpleNamespace(
        get=lambda name: None if known is None else SimpleNamespace(id=known),
        resolve=lambda name: place,
        query=lambda **_: Page.of([] if near is None else [SimpleNamespace(id=near)]),
    )
    service = TargetService.__new__(TargetService)
    service.astrometrics = SimpleNamespace(targets=targets)
    return service


def _place(source: str = "simbad") -> SimpleNamespace:
    """Make an answer of the library's name lookup.

    Returns
    -------
    place : `SimpleNamespace`
        Where the name points.
    """
    return SimpleNamespace(source=source, ra_deg=10.68, dec_deg=41.27, target=SimpleNamespace(id="M 31"))


@pytest.mark.parametrize(
    ("service", "name", "expected"),
    [
        (_service(known="M 31"), "M 31", ("M 31", True)),
        (_service(place=_place("target")), "Andromeda Galaxy", ("M 31", True)),
        (_service(place=_place(), near="M 31"), "NGC 224", ("M 31", True)),
        (_service(place=_place()), "M 74", (None, True)),
        (_service(), "Nothing Known", (None, False)),
        (_service(), "Jupiter", (None, True)),
    ],
)
def test_what_a_name_means(service: TargetService, name: str, expected: tuple[str | None, bool]) -> None:
    """A target by any of its names, a new object, or nothing."""
    answer = service.lookup_target(name)

    assert (answer.target_id, answer.found) == expected


def test_an_empty_name_is_refused() -> None:
    """There is nothing to look up."""
    with pytest.raises(InvalidArgumentError):
        _service().lookup_target("  ")
