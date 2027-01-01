"""Purpose: Prove what the app does when the telescope misbehaves.

Description: Short runs of the simulated evening (see
``test_integration_night_live.py``), each with one or two faults of
`simulator.trouble` turned on, as they happened at the real telescope. The
app's backend, KStars, PHD2, INDI and the driver of the real mount run for
real. What the app says is read from its live events, which its screens show.

- **Set start and camera angle.** The Ekos option that waits for a camera
  rotator is on beforehand, and the mount reports "not a number". The session
  goes from alignment to guiding by itself, and the second target is taken at
  its set time.
- **Drop-outs.** The guide camera and then the mount drop out while pictures
  are taken. Each raises one alert. The mount comes back with an old park, and
  one alert says that it does not track. Afterwards the night's results tell
  of the faults in the telescope computer's log.
- **Wrong clock.** The app says so, and connects nothing.
- **PHD2 hangs at switch-on.** The app says that PHD2 is not connected, and
  takes it back once it answers.

Each takes 3 to 20 minutes, so they run only with ``ASTROMETRICS_LONG_LIVE=1``
and by name; no workflow runs them. They need what the evening needs, and its
home folder of their own:

    HOME=$(mktemp -d ~/.cache/evening.XXXXXX) PYTEST_DEBUG_TEMPROOT=~/.cache \
        ASTROMETRICS_LONG_LIVE=1 .venv/bin/python -m pytest -s \
        simulator/test/test_integration_faults_live.py
"""

import json
import os
import signal
import subprocess
import threading
import time
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

import psutil
import pytest
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from astrometricslib.arguments import observing_night_id
from simulator import ekos_options, mount_driver, trouble
from simulator.phd2_launch import GUIDE_CAMERA_DEVICE as GUIDE_CAMERA
from simulator.test import evening_isolation as isolation
from simulator.test.test_integration_night_live import (
    OPERATOR_LIMIT_S,
    PLACES,
    SECOND_TARGET,
    Evening,
    Step,
    date_taken,
    evening,
    sexagesimal,
    the_app_takes_command,
)

__all__ = ["evening"]

pytestmark = pytest.mark.skipif(
    not os.environ.get("ASTROMETRICS_LONG_LIVE"),
    reason="Takes up to 20 minutes each; set ASTROMETRICS_LONG_LIVE=1 to run them.",
)

ROTATOR_OPTION = "AstrometryUseRotator"

FIRST_TARGET = SECOND_TARGET
"""M 39, where the evening's pictures are drawn and not delivered."""
TIMED_TARGET = "M 92"
TIMED_PLACE = (17.285, 43.136)
"""Near M 13, for which the evening chooses its site."""

SET_START_AFTER_S = 1200.0
"""The set start, counted from the moment the plan is made. The app begins on
it about 6 minutes earlier, and Ekos begins no other target in the 10 minutes
before that."""
PHD2_MISSING = "PHD2 not connected"

LATE_LIMIT_S = 180.0
"""How far the first picture may be from the set time. The app begins earlier
by the usual time of a move and an alignment, which differs from night to
night."""


@pytest.fixture(autouse=True)
def faults(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn on the faults of a test before the telescope starts.

    The mount has the real one's driver, and Ekos waits for a camera rotator
    unless the app turns that off.
    """
    monkeypatch.setenv(trouble.TROUBLE_VARIABLE, request.param)
    monkeypatch.setenv(mount_driver.MOUNT_VARIABLE, "real")
    # It comes with KStars, which is installed for the account.
    monkeypatch.setattr(mount_driver, "FLATPAK_FOLDERS", isolation.FLATPAK_FOLDERS)
    monkeypatch.setitem(ekos_options.OWN_SETTINGS["Align"], ROTATOR_OPTION, True)


def _no_constant(name: str) -> None:
    """Refuse ``NaN`` and its like, as a browser does.

    Raises
    ------
    ValueError
        Always.
    """
    raise ValueError(f"{name} is not JSON")


class Screen:
    """An open window of the app: it gets each live event.

    Parameters
    ----------
    evening : `Evening`
        The running app.
    """

    def __init__(self, evening: Evening) -> None:
        """Open the connection and listen, until the app ends."""
        app = evening.app
        address = app.base_url.replace("http", "ws", 1)
        self._address = f"{address}/ws/events?token={app._get_session_token()}"
        self.state: dict[str, Any] = {}
        #: Each alert once: when it came first and last, and its words.
        self.alerts: dict[str, dict[str, Any]] = {}
        #: Events that a window could not read.
        self.unreadable: list[str] = []
        self.events = 0
        self._thread = threading.Thread(target=self._listen, daemon=True)
        self._thread.start()

    def _listen(self) -> None:
        """Take each event in until the app closes."""
        with suppress(ConnectionClosed, OSError), connect(self._address, max_size=None) as link:
            for text in link:
                self.events += 1
                try:
                    event = json.loads(text, parse_constant=_no_constant)
                except ValueError as error:
                    self.unreadable.append(str(error))
                    continue
                if event.get("action") == "system_state_update":
                    self._take(event["payload"])

    def _take(self, state: dict[str, Any]) -> None:
        """Keep what the window shows now."""
        self.state = state
        now = time.time()
        # None until the app knows of any.
        alerts = state["alerts"] or []
        present = {alert["id"] for alert in alerts}
        for alert in alerts:
            if alert["id"] not in self.alerts:
                print(f"{datetime.now():%H:%M:%S} alert: {alert['message']} [{alert['id']}]", flush=True)
                self.alerts[alert["id"]] = {"message": alert["message"], "from": now, "to": None}
        for name, kept in self.alerts.items():
            if kept["to"] is None and name not in present:
                kept["to"] = now
                print(f"{datetime.now():%H:%M:%S} over: {kept['message']}", flush=True)

    def showing(self) -> list[str]:
        """Give the words of the alerts that show now.

        Returns
        -------
        messages : `list` [`str`]
            In their order.
        """
        return [alert["message"] for alert in self.state.get("alerts") or []]

    def said_since(self, moment: float) -> list[str]:
        """Give the words of the alerts that came since a moment.

        Returns
        -------
        messages : `list` [`str`]
            In their order.
        """
        return [alert["message"] for alert in self.alerts.values() if alert["from"] >= moment]


@pytest.fixture
def screen(evening: Evening) -> Screen:
    """Open a window of the app.

    Returns
    -------
    screen : `Screen`
        It listens.
    """
    return Screen(evening)


def ask_kstars(*words: str) -> Any:
    """Ask KStars over this evening's desktop bus.

    Returns
    -------
    value : `object`
        The first value of its answer.
    """
    command = ["busctl", "--user", "--json=short", *words]
    reply = subprocess.run(command, capture_output=True, text=True, check=True, timeout=30)
    # KStars gives no value back for a change.
    answer = json.loads(reply.stdout or "{}").get("data")
    return answer[0] if isinstance(answer, list) and answer else answer


def ekos_option(name: str) -> bool:
    """Ask KStars for a switch among its options.

    Returns
    -------
    is_on : `bool`
        As it stands now.
    """
    place = ("org.kde.kstars", "/KStars", "org.kde.kstars")
    return ask_kstars("call", *place, "getOption", "s", name)["data"]


def ekos_devices() -> int:
    """Ask Ekos how its devices stand.

    Returns
    -------
    status : `int`
        2 when they are connected, 0 before.
    """
    return ask_kstars("get-property", "org.kde.kstars", "/KStars/Ekos", "org.kde.kstars.Ekos", "indiStatus")


def plan(
    app: Any, name: str, place: tuple[float, float], exposure_s: float, count: int, **timing: str
) -> None:
    """Put a target on tonight's plan, as the app's screen does."""
    ra_hours, dec = place
    app.call("target:create", {"target_id": name, "ra": sexagesimal(ra_hours), "dec": sexagesimal(dec)})
    row = {"frame_type": "LIGHT", "filter": "Luminance", "exposure_s": exposure_s, "count": count}
    observation = app.call("plan:create_observation", {"target": name, "exposures": [row], **timing})
    app.call("plan:add_to_tonight", {"observation_id": observation["id"]})


def wait_for_sky(step: Step, name: str, seen: list[str]) -> None:
    """Wait until pictures of a target are taken, and note each step."""

    def is_imaging() -> bool:
        """Look once.

        Returns
        -------
        is_imaging : `bool`
            `True` once this target's pictures are taken.
        """
        now = step.session()
        assert now["state"] != "paused" and not now["failed"], now
        if now["target_name"] == name and now["step"] and (not seen or seen[-1] != now["step"]):
            seen.append(now["step"])
        return bool(seen) and seen[-1] == "imaging"

    step.until(is_imaging, f"Pictures of {name}")


@pytest.mark.parametrize("faults", ["polar-nan=1"], indirect=True, ids=["not-a-number"])
def test_a_set_start_is_kept_and_no_camera_angle_is_asked(evening: Evening, screen: Screen) -> None:
    """Alignment leads to guiding, and the second target starts on time."""
    app = evening.app
    assert ekos_option(ROTATOR_OPTION) is True, "The fault to be tested is not there."
    the_app_takes_command(evening)
    planned = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=SET_START_AFTER_S)
    plan(app, FIRST_TARGET, PLACES[FIRST_TARGET], 10.0, 4)
    plan(app, TIMED_TARGET, TIMED_PLACE, 10.0, 4, timing="START_AT", timing_at=planned.isoformat())
    rows = app.call("plan:current_schedule")["observations"]
    print("The plan:", [(row["target_id"], row.get("expected_start_utc")) for row in rows])

    with evening.step("The first target, with the rotator option on before", 600) as step:
        # The app turned it off when it connected the devices. Somebody may
        # turn it on again in Ekos before the session.
        assert ekos_option(ROTATOR_OPTION) is False
        place = ("org.kde.kstars", "/KStars", "org.kde.kstars")
        ask_kstars("call", *place, "setOption", "sv", ROTATOR_OPTION, "b", "true")
        assert ekos_option(ROTATOR_OPTION) is True
        app.call("sequencer:begin")
        steps: list[str] = []
        wait_for_sky(step, FIRST_TARGET, steps)
        assert ekos_option(ROTATOR_OPTION) is False
        print(f"steps of {FIRST_TARGET}: {steps}")
        assert steps.index("aligning") < steps.index("guiding") < steps.index("imaging"), steps

    with evening.step("The second target at its time", SET_START_AFTER_S + 600) as step:
        steps = []
        wait_for_sky(step, TIMED_TARGET, steps)
        step.until(lambda: step.session()["state"] == "done", "The end", every_s=2.0)
        first = min(map(date_taken, evening.frames(TIMED_TARGET)))
        late_s = (first - planned).total_seconds()
        print(f"set start {planned:%H:%M:%S}, first picture {first:%H:%M:%S}: {late_s:+.0f} s")
        assert len(evening.frames(FIRST_TARGET)) == len(evening.frames(TIMED_TARGET)) == 4
        assert max(map(date_taken, evening.frames(FIRST_TARGET))) < first
        assert abs(late_s) <= LATE_LIMIT_S

    # "Not a number" reached the app the whole time, and no window lost an
    # event to it.
    told = app.call("telescope:indi_properties", {"device": mount_driver.REAL_MOUNT})
    print("the mount's polar error:", told.get("SYNCPOLARALIGN", told) if isinstance(told, dict) else told)
    print(f"{screen.events} live events")
    assert screen.events > 20 and screen.unreadable == []


def device_step(step: Step, screen: Screen, words: str, limit_s: float) -> float:
    """Wait until an alert shows, and give when it came.

    Returns
    -------
    came : `float`
        Unix seconds.
    """
    deadline = time.monotonic() + limit_s
    while words not in " | ".join(screen.showing()):
        assert time.monotonic() < deadline, f"No '{words}' in {limit_s:.0f} s; shown: {screen.showing()}"
        time.sleep(0.5)
    return time.time()


def press_connect(evening: Evening, device: str) -> None:
    """Connect a device as the app's Connect button does."""
    evening.app.call(
        "telescope:set_indi_property",
        {"device": device, "name": "CONNECTION", "element": "CONNECT", "value": "On"},
    )


def is_off(evening: Evening, device: str) -> bool:
    """Say whether a device is still disconnected.

    PHD2 tries to connect its camera again by itself, and sometimes is first.
    The app then refuses a Connect, as for any device that works.

    Returns
    -------
    is_off : `bool`
        As its connect switch says.
    """
    properties = evening.app.call("telescope:indi_properties", {"device": device})
    return properties["CONNECTION"]["elements"]["CONNECT"] != "On"


@pytest.mark.parametrize(
    "faults", ["guide-drop=30,mount-drop=240,computer-faults=1"], indirect=True, ids=["drop-outs"]
)
def test_each_drop_out_is_told_once_and_the_night_keeps_a_record(evening: Evening, screen: Screen) -> None:
    """The guide camera, then the mount, which comes back parked."""
    app = evening.app
    the_app_takes_command(evening)
    plan(app, FIRST_TARGET, PLACES[FIRST_TARGET], 10.0, 60)
    with evening.step("Pictures", 600) as step:
        app.call("sequencer:begin")
        wait_for_sky(step, FIRST_TARGET, [])

    with evening.step("The guide camera drops out", 300) as step:
        began = time.time()
        device_step(step, screen, "guide camera", 120)
        time.sleep(20.0)
        told = [words for words in screen.said_since(began) if "guide camera" in words.lower()]
        assert len(told) == 1, screen.said_since(began)
        if is_off(evening, GUIDE_CAMERA):
            press_connect(evening, GUIDE_CAMERA)
        step.until(lambda: told[0] not in screen.showing(), "The end of the alert")

    with evening.step("The mount drops out and comes back", 420) as step:
        began = time.time()
        device_step(step, screen, "mount is disconnected", 300)
        time.sleep(15.0)
        press_connect(evening, mount_driver.REAL_MOUNT)
        back = time.time()
        step.until(lambda: "mount is disconnected" not in " ".join(screen.showing()), "The mount")
        # Long enough for an alert of each kind.
        time.sleep(90.0)
        stopped = [
            words
            for words in screen.said_since(back - 1.0)
            if "tracking" in words or "park position" in words
        ]
        # PHD2 has the mount back too, so nothing says that it lost it.
        assert "PHD2 lost the mount" not in screen.said_since(began)
        print("since the drop-out:", screen.said_since(began), "| session:", step.session_words())
        assert len(stopped) == 1, screen.said_since(began)
        assert stopped[0] in screen.showing()

    with evening.step("The end, and the night's results", 300) as step:
        app.call("sequencer:stop", {"park": False})
        step.until(lambda: step.session()["state"] not in ("running", "paused"), "The stop")
        app.call("telescope:sync_logs", timeout=120.0)
        night = app.call("performance:get", {"night": observing_night_id(time.time())})
        health = night["health"]
        print("health:", health)
        assert health["lowest_voltage_v"] == pytest.approx(11.4)
        kinds = [event["kind"] for event in health["events"]]
        assert {"computer_restart", "device_lost", "low_voltage"} <= set(kinds), kinds
        [lost] = [event for event in health["events"] if event["kind"] == "device_lost"]
        assert "ASI120MC-S" in lost["device"] or lost["device"] == "Guide camera"


@pytest.mark.parametrize("faults", ["clock=-349200"], indirect=True, ids=["clock"])
def test_a_wrong_clock_is_told_and_nothing_is_connected(evening: Evening, screen: Screen) -> None:
    """4 days and 1 hour behind, as on 29 December 2026."""
    with evening.step("The app looks at the clock", 180) as step:
        outcome = evening.app.call(
            "observatory:enter_controller_mode", {"reason": "test", "shadow_first": True}
        )
        print("allowed:", sorted(outcome["applied"]))
        words = "Telescope clock is 4 days 1 hour behind"
        step.until(lambda: words in screen.showing(), f"'{words}'")
        time.sleep(20.0)
        assert screen.showing() == [words]
        assert ekos_devices() == 0
        told = evening.app.call("telescope:status")
        print("connection:", told["connection_status"], told.get("connection_note"))


def phd2_program(evening: Evening) -> psutil.Process:
    """Find the real PHD2 of this evening.

    Returns
    -------
    program : `psutil.Process`
        The program itself, not the screen around it.
    """
    started = psutil.Process(evening.world._processes["phd2"].pid)
    [program] = [item for item in started.children(recursive=True) if item.name().startswith("phd2")]
    return program


def wait_for_phd2_note(evening: Evening) -> None:
    """Let the app command the telescope, and wait until it misses PHD2."""
    with evening.step("PHD2 does not answer", OPERATOR_LIMIT_S) as step:
        began = time.monotonic()
        evening.app.call("observatory:enter_controller_mode", {"reason": "test", "shadow_first": True})
        step.until(
            lambda: evening.app.call("telescope:status").get("guiding_note") == PHD2_MISSING,
            f"'{PHD2_MISSING}'",
        )
        print(f"told {time.monotonic() - began:.0f} s after the app may command")
        # It is a status beside the guiding: the other devices are there.
        assert ekos_devices() == 2


@pytest.mark.parametrize("faults", [""], indirect=True, ids=["phd2-hangs"])
def test_a_phd2_that_hangs_is_told_and_is_taken_back_when_it_answers(
    evening: Evening, screen: Screen
) -> None:
    """Stopped at switch-on: it takes a connection and answers nothing."""
    program = phd2_program(evening)
    program.send_signal(signal.SIGSTOP)
    try:
        wait_for_phd2_note(evening)
    finally:
        program.send_signal(signal.SIGCONT)
    with evening.step("PHD2 answers again", 300) as step:
        press_connect(evening, GUIDE_CAMERA)
        step.until(lambda: evening.app.call("telescope:status").get("guiding_note") is None, "The note's end")


@pytest.mark.parametrize("faults", [""], indirect=True, ids=["phd2-closed"])
def test_a_phd2_that_is_not_open_is_told(evening: Evening, screen: Screen) -> None:
    """As when it waits at its own question: nothing listens at its port."""
    phd2_program(evening).kill()
    wait_for_phd2_note(evening)
