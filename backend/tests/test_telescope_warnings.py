"""Purpose: Test the alerts for the park position, tracking and the clock.

Description: The clock difference, the mount's status and where the session
stands are given here. What a real mount and telescope computer report needs
the full simulator.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.services.infrastructure.astrometrics_service import AstrometricsService
from backend.services.observatory import telescope_warnings
from backend.services.observatory.telescope_service import TelescopeService
from backend.services.observatory.telescope_warnings import TelescopeWarnings

_PARKED = {"tracking_status": "Parked"}
_PARK_WORDS = "Mount is not at its park position"
_STOPPED = "Stopped tracking"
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


class _Session:
    """A session that reads the mount every 2 seconds."""

    def __init__(self) -> None:
        """Start with nothing seen."""
        self.now = [1_800_000_000.0]
        self.warnings = _warnings(None, self.now)
        self.ids: set[str] = set()
        """Every alert that was ever raised."""

    def stays(
        self,
        tracking: str,
        step: str | None = "imaging",
        seconds: float = 60.0,
        *,
        phase: str | None = "running",
        connected: bool = True,
        **told: bool,
    ) -> list[str]:
        """Have the mount and the session stay so for a while.

        Returns
        -------
        messages : `list` [`str`]
            The words raised at the end.
        """
        status = {
            "tracking_status": tracking,
            "connection_status": "Connected" if connected else "Disconnected",
        }
        alerts: list[dict[str, str]] = []
        for _ in range(int(seconds / 2)):
            self.now[0] += 2.0
            takes_the_sky = phase == "running" and step == "imaging"
            alerts = self.warnings.alerts(status, takes_the_sky=takes_the_sky, phase=phase, step=step, **told)
            self.ids |= {alert["id"] for alert in alerts}
        return [alert["message"] for alert in alerts]


def _tracking() -> _Session:
    """Give a session that takes pictures with a mount that tracks.

    Returns
    -------
    session : `_Session`
        The session.
    """
    session = _Session()
    assert session.stays("Tracking") == []
    return session


@pytest.mark.parametrize(
    ("tracking", "step"),
    [
        ("Idle", "imaging"),
        ("Not Tracking", "guiding"),
        ("Idle", "aligning"),
        ("Not Tracking", "focusing"),
        ("Idle", "waiting"),
        ("Parked", "waiting"),
    ],
)
def test_a_mount_that_stops_in_a_session_is_told_once(tracking: str, step: str) -> None:
    """After half a minute, and until it tracks again."""
    session = _tracking()

    assert session.stays(tracking, step, 28.0) == []
    assert session.stays(tracking, step, 600.0) == [_STOPPED]
    assert len(session.ids) == 1
    assert session.stays("Tracking", step) == []


def test_a_mount_that_never_tracked_is_told_at_a_step_that_needs_it() -> None:
    """Pictures of the sky are taken, so it must follow the sky."""
    assert _Session().stays("Idle", "imaging") == [_STOPPED]


def test_a_dropped_mount_that_comes_back_parked_is_told() -> None:
    """Its driver brings back an old park, and Ekos waits."""
    session = _tracking()

    assert session.stays("Idle", "imaging", 40.0, connected=False, is_lost=True) == []
    assert session.stays("Parked", "imaging", 10.0) == []
    assert session.stays("Parked", "waiting", 600.0) == [_STOPPED]
    assert len(session.ids) == 1


def test_a_raised_alert_gives_way_to_the_dropped_mount_and_holds_without_an_answer() -> None:
    """A mount that is gone has its own alert; a lost answer says nothing."""
    session = _tracking()
    assert session.stays("Idle", "waiting") == [_STOPPED]

    assert session.stays("Idle", "waiting", connected=False) == [_STOPPED]
    assert session.stays("Idle", "waiting", phase="offline") == [_STOPPED]
    assert len(session.ids) == 1
    assert session.stays("Idle", "waiting", connected=False, is_lost=True) == []


@pytest.mark.parametrize("unread", [{"connected": False}, {"phase": "offline"}], ids=["mount", "session"])
def test_nothing_is_judged_while_it_cannot_be_read(unread: dict) -> None:
    """A computer that is off is a status."""
    assert _tracking().stays("Idle", "imaging", **unread) == []


@pytest.mark.parametrize(
    ("step", "phase"),
    [
        (None, "running"),
        ("parking", "closing"),
        ("imaging", "paused"),
        ("imaging", "closing"),
        ("imaging", None),
    ],
    ids=["darks or a set time", "park at the end", "pause", "stop or park of yours", "no session"],
)
@pytest.mark.parametrize("tracking", ["Idle", "Parked"])
def test_nothing_is_told_when_the_session_asks_nothing(
    tracking: str, step: str | None, phase: str | None
) -> None:
    """Also an alert that was raised goes."""
    assert _tracking().stays(tracking, step, 600.0, phase=phase) == []
    raised = _tracking()
    assert raised.stays("Idle", "waiting") == [_STOPPED]
    assert raised.stays(tracking, step, 2.0, phase=phase) == []


@pytest.mark.parametrize("tracking", ["Idle", "Parked"])
def test_nothing_is_told_before_the_session_took_the_sky(tracking: str) -> None:
    """A session started early waits, and moves to its first target."""
    session = _Session()

    assert session.stays(tracking, "waiting", 3600.0) == []
    assert session.stays("Slewing", "moving") == []
    assert session.stays(tracking, "waiting") == []


@pytest.mark.parametrize(
    ("tracking", "step"),
    [("Slewing", "moving"), ("Slewing", "imaging"), ("Slewing", "waiting"), ("Idle", "moving")],
    ids=["slew", "meridian flip", "slew while waiting", "still between two moves"],
)
def test_a_move_is_no_stop(tracking: str, step: str) -> None:
    """The mount tracks again when it arrives."""
    assert _tracking().stays(tracking, step, 600.0) == []


def test_a_park_that_is_seen_moving_is_no_stop() -> None:
    """As when Ekos parks until a later target."""
    session = _tracking()

    assert session.stays("Parking", "waiting", 20.0) == []
    assert session.stays("Parked", "waiting", 3600.0) == []


def test_a_night_that_only_reads_parking_is_told() -> None:
    """Every target was given up, and no park was seen: the mount dropped."""
    session = _tracking()

    assert session.stays("Idle", "parking", 40.0, connected=False, is_lost=True) == []
    assert session.stays("Parked", "parking", 600.0) == [_STOPPED]
    assert len(session.ids) == 1


def test_a_night_that_reads_parking_and_parks_is_not_told() -> None:
    """The mount is seen on its way to the park position."""
    session = _tracking()

    assert session.stays("Tracking", "parking") == []
    assert session.stays("Parking", "parking", 20.0) == []
    assert session.stays("Parked", "parking", 600.0) == []


def test_a_standing_axis_tells_the_stop_alone() -> None:
    """Also after that alert has ended and the mount still stands."""
    session = _tracking()

    assert session.stays("Tracking", is_told=True) == []
    assert session.stays("Idle", is_told=True) == []
    assert session.stays("Idle", "waiting", 3600.0) == []
    assert session.stays("Tracking") == []
    assert session.stays("Idle") == [_STOPPED]


@pytest.mark.parametrize("tracking", ["Parked elsewhere", "Parked"])
def test_the_park_position_tells_the_stop_alone(tracking: str) -> None:
    """It lasts while the stop does, also once Ekos gives the picture up."""
    session = _tracking()

    assert session.stays(tracking, "imaging") == [_PARK_WORDS]
    assert session.stays(tracking, "waiting", 3600.0) == [_PARK_WORDS]
    assert len(session.ids) == 1
    assert session.stays("Tracking", "waiting") == []


def test_a_stop_that_was_told_keeps_its_words_when_the_mount_says_parked() -> None:
    """Still one alert, also while pictures are said to be taken."""
    session = _tracking()
    assert session.stays("Idle") == [_STOPPED]

    assert session.stays("Parked", "imaging", 600.0) == [_STOPPED]
    assert len(session.ids) == 1


def test_focusing_alone_asks_nothing_of_the_mount() -> None:
    """The focus tool can also run before the night has moved the telescope."""
    assert _Session().stays("Parked", "focusing", 600.0) == []


def test_a_park_at_the_wrong_place_takes_the_place_of_the_stop() -> None:
    """One trouble is shown at a time."""
    session = _tracking()
    assert session.stays("Idle", "waiting") == [_STOPPED]

    assert session.stays("Parked elsewhere", "waiting") == [_PARK_WORDS]


@pytest.mark.parametrize(
    ("dark", "waits", "words"),
    [(False, False, [_STOPPED]), (True, False, []), (False, True, [])],
    ids=["a picture", "darks", "a set time"],
)
def test_the_poll_tells_the_watch_what_the_session_asks(
    monkeypatch: pytest.MonkeyPatch, dark: bool, waits: bool, words: list[str]
) -> None:
    """Darks and a wait for a set time ask nothing of the mount."""
    monkeypatch.setattr(telescope_warnings, "STOPPED_SECONDS", 0.0)
    state = AstrometricsService(socket_manager=None)
    wayfinder = MagicMock()
    wayfinder.observatory.get_status.return_value = SimpleNamespace(
        remote=SimpleNamespace(clock_difference_s=None), device_properties={}
    )
    service = TelescopeService(wayfinder=wayfinder, astrometrics_service=state)
    service.set_night_phase(lambda: "running")
    service.set_session_step(lambda: "imaging")
    service.set_download_folder(lambda: "Dark" if dark else None)
    service.set_mount_excuses(lambda: waits, lambda: False)
    status = {"tracking_status": "Idle", "connection_status": "Connected"}
    service.get_status = MagicMock(return_value=status)

    service.poll()

    assert [alert["message"] for alert in state.get_state()["alerts"]] == words


@pytest.mark.parametrize(("unasked", "words"), [(True, [_STOPPED]), (False, [])], ids=["waits", "ends"])
def test_the_poll_takes_a_park_that_nobody_asked_for_as_running(
    monkeypatch: pytest.MonkeyPatch, unasked: bool, words: list[str]
) -> None:
    """The session says "closing" for both; only a real end asks nothing."""
    monkeypatch.setattr(telescope_warnings, "STOPPED_SECONDS", 0.0)
    state = AstrometricsService(socket_manager=None)
    wayfinder = MagicMock()
    wayfinder.observatory.get_status.return_value = SimpleNamespace(
        remote=SimpleNamespace(clock_difference_s=None), device_properties={}
    )
    service = TelescopeService(wayfinder=wayfinder, astrometrics_service=state)
    service.set_night_phase(lambda: "running")
    service.set_session_step(lambda: "imaging")
    service.get_status = MagicMock(
        return_value={"tracking_status": "Tracking", "connection_status": "Connected"}
    )
    service.poll()
    service.set_night_phase(lambda: "closing")
    service.set_session_step(lambda: "parking")
    service.set_mount_excuses(lambda: False, lambda: unasked)
    service.get_status.return_value = {"tracking_status": "Parked", "connection_status": "Connected"}

    service.poll()

    assert [alert["message"] for alert in state.get_state()["alerts"]] == words
