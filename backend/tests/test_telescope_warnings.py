"""Purpose: Test the alerts for a wrong park position and a wrong clock.

Description: The clock difference and the mount's status are given here. What
a real mount and telescope computer report needs the full simulator.
"""

import pytest

from backend.services.observatory.telescope_warnings import TelescopeWarnings

_PARKED = {"tracking_status": "Parked"}
_ELSEWHERE = {"tracking_status": "Parked elsewhere"}


def _warnings(difference: float | None, now: list[float] | None = None) -> TelescopeWarnings:
    """Make the watch with a clock already read.

    Returns
    -------
    warnings : `TelescopeWarnings`
        The watch.
    """
    moment = now or [1_800_000_000.0]
    warnings = TelescopeWarnings(lambda: difference, clock=lambda: moment[0])
    warnings.read_clock()
    return warnings


def _words(warnings: TelescopeWarnings, status: dict[str, str]) -> list[str]:
    """Give the words raised now.

    Returns
    -------
    messages : `list` [`str`]
        Their messages.
    """
    return [alert["message"] for alert in warnings.alerts(status)]


@pytest.mark.parametrize(
    ("difference", "words"),
    [
        (-349_200.0, "Telescope clock is 4 days 1 hour behind"),
        (7_320.0, "Telescope clock is 2 hours 2 minutes ahead"),
        (-61.0, "Telescope clock is 1 minute 1 second behind"),
        (86_400.0, "Telescope clock is 1 day ahead"),
        (12.0, "Telescope clock is 12 seconds ahead"),
    ],
)
def test_a_wrong_clock_is_told_with_its_two_largest_units(difference: float, words: str) -> None:
    """Behind or ahead of this computer."""
    assert _words(_warnings(difference), _PARKED) == [words]


@pytest.mark.parametrize("difference", [0.0, -3.0, None], ids=["right", "seconds off", "not known"])
def test_a_clock_that_is_right_or_unknown_is_not_told(difference: float | None) -> None:
    """A few seconds is the time it takes to ask."""
    assert _words(_warnings(difference), _PARKED) == []


def test_a_mount_parked_at_the_wrong_place_is_told_once() -> None:
    """Under one id for as long as it lasts."""
    now = [1_800_000_000.0]
    warnings = _warnings(None, now)

    (first,) = warnings.alerts(_ELSEWHERE)
    now[0] += 30.0
    (second,) = warnings.alerts(_ELSEWHERE)

    assert first["message"] == "Mount is not at its park position"
    assert (first["kind"], second["id"]) == ("telescope_warning", first["id"])
    assert warnings.alerts(_PARKED) == []


def test_a_parked_mount_that_takes_the_sky_is_told_once_it_lasts() -> None:
    """As after a reconnect, when its driver brings back an old park."""
    now = [1_800_000_000.0]
    warnings = _warnings(None, now)
    park_words = "Mount is not at its park position"

    def at(seconds: float, takes_the_sky: bool = True) -> list[str]:
        """Give the words raised so many seconds in.

        Returns
        -------
        messages : `list` [`str`]
            Their messages.
        """
        now[0] = 1_800_000_000.0 + seconds
        return [alert["message"] for alert in warnings.alerts(_PARKED, takes_the_sky=takes_the_sky)]

    assert at(0) == []
    assert at(29) == []
    assert at(30) == [park_words]
    # Darks, or a night that ended, are no trouble.
    assert at(40, takes_the_sky=False) == []
    assert at(50) == []


def test_an_unreachable_computer_leaves_no_clock_alert() -> None:
    """A computer that is off is a status, not a problem to tell."""
    warnings = _warnings(-3600.0)

    def unreachable() -> float:
        """Fail as the library does for a computer that does not answer.

        Raises
        ------
        OSError
            Always.
        """
        raise OSError("no route")

    warnings._read = unreachable
    warnings.read_clock()

    assert _words(warnings, _PARKED) == []


def test_the_clock_is_asked_once_a_minute() -> None:
    """On a thread of its own, so the status is never held up."""
    now = [1_800_000_000.0]
    asked = []
    warnings = TelescopeWarnings(lambda: asked.append(1) or 0.0, clock=lambda: now[0])

    for step in (0.0, 2.0, 61.0):
        now[0] += step
        warnings.look()
        warnings._thread.join(timeout=5.0)

    assert len(asked) == 2
