"""Purpose: Check when the backend raises the "Guiding lost" alert.

Description: `GuidingLossWatch` is fed with made-up telescope statuses on a
fake clock. It must raise one alert when pictures go on for a minute without
the guiding that ran before, keep quiet for a normal move, and take the alert
down again. `TelescopeService` must feed it from the background poll only and
put the alert in the system state.
"""

import json
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

from backend.services.infrastructure.astrometrics_service import AstrometricsService
from backend.services.observatory.guiding_loss_watch import GuidingLossWatch
from backend.services.observatory.telescope_service import TelescopeService
from wayfindinglib.drivers.phd2.phd2_events import GuideStateTracker

POLL_SECONDS = 2.0
"""Seconds between two statuses, as the background loop polls."""


class Night:
    """A watch fed with statuses as time passes on a fake clock."""

    def __init__(self) -> None:
        """Start with the camera exposing and guiding running."""
        self.now = 1_800_000_000.0
        self.camera = "Exposing (30s)"
        self.guiding = True
        self.tracking = "Tracking"
        self.step_name: str | None = None
        self.reading: float | None = None
        self.error = 1.0
        self.history: list[dict] = []
        self.guider: str | None = None
        self.watch = GuidingLossWatch(clock=lambda: self.now, limit=lambda: 6.4)

    def step(self) -> None:
        """Let one poll interval pass and give the watch a status."""
        self.now += POLL_SECONDS
        if self.guiding:
            self.reading = self.now
            self.history = [*self.history[-99:], {"time": self.now, "dra": self.error, "ddec": 0.0}]
        self.watch.observe(
            {
                "camera_status": self.camera,
                "tracking_status": self.tracking,
                "guiding_history": self.history,
                "guiding_state": self.guider,
            },
            self.step_name,
        )

    def run(self, seconds: float, *, camera: str | None = None, guiding: bool | None = None) -> list[str]:
        """Let time pass, maybe with the camera or the guider changed.

        Parameters
        ----------
        seconds : `float`
            How long to poll for.
        camera : `str`, optional
            The camera status from now on.
        guiding : `bool`, optional
            Whether guide readings arrive from now on.

        Returns
        -------
        ids : `list` of `str`
            The ids of the alerts raised at the end.
        """
        self.camera = self.camera if camera is None else camera
        self.guiding = self.guiding if guiding is None else guiding
        for _ in range(int(seconds / POLL_SECONDS)):
            self.step()
        return [alert["id"] for alert in self.watch.alerts()]


def test_guiding_lost_during_a_picture_raises_one_alert() -> None:
    """A minute without readings raises one alert, which stays with its id."""
    night = Night()
    night.run(30)

    assert night.run(50, guiding=False) == []
    raised = night.run(20)
    assert len(raised) == 1
    assert night.run(600) == raised
    alert = night.watch.alerts()[0]
    assert (alert["kind"], alert["message"]) == (
        "guiding_lost",
        "Guiding lost. Check the guide star and the guider.",
    )
    since = datetime.fromisoformat(alert["since"])
    assert since.utcoffset().total_seconds() == 0
    assert since.timestamp() == night.reading


def test_the_id_is_made_from_the_last_guide_reading() -> None:
    """The same loss gets the same id, whoever works it out."""
    night = Night()
    night.run(30)
    night.run(100, guiding=False)

    assert night.watch.alerts()[0]["id"] == f"guiding_lost:{int(night.reading)}"


def test_a_stop_for_a_move_raises_nothing() -> None:
    """Guiding that stops for a move and comes back before the pictures."""
    night = Night()
    night.run(40, camera="Idle")

    assert night.run(8, camera="Exposing (5s)", guiding=False) == []
    assert night.run(60, camera="Idle") == []
    assert night.run(300, camera="Exposing (300s)", guiding=True) == []


def test_guiding_that_never_comes_back_after_a_move_is_told() -> None:
    """The pictures after the move are unguided."""
    night = Night()
    night.run(30, camera="Idle")
    night.run(90, guiding=False)

    assert night.run(50, camera="Exposing (300s)") == []
    assert len(night.run(20)) == 1


def test_a_short_pause_stays_in_the_same_run_of_pictures() -> None:
    """Short pauses between pictures do not start the run again."""
    night = Night()
    night.run(30)
    night.guiding = False

    for _ in range(5):
        night.run(20, camera="Exposing (20s)")
        night.run(8, camera="Idle")

    assert len(night.watch.alerts()) == 1


def test_a_second_loss_has_a_new_id() -> None:
    """Guiding that runs again clears the alert; the next loss is new."""
    night = Night()
    night.run(30)
    first = night.run(100, guiding=False)

    assert night.run(4, guiding=True) == []
    second = night.run(100, guiding=False)

    assert len(first) == len(second) == 1
    assert first != second


def test_an_idle_camera_raises_nothing() -> None:
    """Guiding stopped between pictures may be meant."""
    night = Night()
    night.run(30, camera="Idle")

    assert night.run(900, guiding=False) == []


def test_never_guided_raises_nothing() -> None:
    """Without guiding before, nothing was lost."""
    night = Night()

    assert night.run(300, guiding=False) == []


def test_ten_minutes_without_a_picture_clear_the_alert() -> None:
    """The alert goes once the pictures ended, and is not raised again."""
    night = Night()
    night.run(30)
    raised = night.run(100, guiding=False)

    assert night.run(590, camera="Idle") == raised
    assert night.run(20) == []
    assert night.run(300, camera="Exposing (300s)") == []


def test_a_parked_mount_forgets_that_guiding_ran() -> None:
    """Darks taken with the mount parked after the night raise nothing."""
    night = Night()
    night.run(30)
    night.tracking = "Parked"

    assert night.run(600, camera="Exposing (300s)", guiding=False) == []
    night.tracking = "Tracking"
    assert night.run(300) == []
    night.run(30, guiding=True)
    assert len(night.run(100, guiding=False)) == 1


def test_parking_clears_a_raised_alert() -> None:
    """A parked mount takes no pictures of the sky to guide."""
    night = Night()
    night.run(30)
    assert len(night.run(100, guiding=False)) == 1

    night.tracking = "Parked"
    assert night.run(4) == []


def test_only_the_poll_feeds_the_watch_and_the_state_gets_the_alert() -> None:
    """A screen or phone reading the status does not move the rule on."""
    state = AstrometricsService(socket_manager=None)
    service = TelescopeService(wayfinder=MagicMock(), astrometrics_service=state)
    night = Night()
    night.run(30)
    night.run(100, guiding=False)
    service._guiding_watch = night.watch
    service.get_status = MagicMock(return_value={"camera_status": "Exposing (30s)", "guiding_history": []})

    assert state.get_state()["alerts"] is None
    service.poll()

    assert state.get_state()["alerts"] == night.watch.alerts()
    assert state.get_state()["alerts"][0]["kind"] == "guiding_lost"


def test_the_alerts_are_unknown_until_the_telescope_was_read() -> None:
    """After a start an empty list would take down an alert that may hold."""
    state = AstrometricsService(socket_manager=None)
    service = TelescopeService(wayfinder=MagicMock(), astrometrics_service=state)
    service.get_status = MagicMock(return_value={"connection_status": "Disconnected"})

    service.poll()
    # Never leave the key out: an old phone app then uses its own rule.
    assert "alerts" in state.get_state()
    assert state.get_state()["alerts"] is None

    service.get_status.return_value = {"connection_status": "Connected"}
    service.poll()
    assert state.get_state()["alerts"] == []

    # Once known, going offline does not make it unknown again.
    service.get_status.return_value = {"connection_status": "Disconnected"}
    service.poll()
    assert state.get_state()["alerts"] == []


def test_guiding_that_runs_away_counts_as_lost() -> None:
    """Pictures trail although the guider runs, so the same alert is raised."""
    night = Night()
    assert night.run(120) == []
    night.error = 95.0
    raised = night.run(90)
    assert len(raised) == 1
    assert raised[0].startswith("guiding_far_off:")
    assert night.watch.alerts()[0]["kind"] == "guiding_lost"
    assert night.run(300) == raised
    night.error = 1.0
    assert night.run(90) == []


def test_one_jump_or_a_large_usual_error_is_no_loss() -> None:
    """A dither, a gust or a poor night within the limit raises nothing."""
    night = Night()
    night.run(60)
    night.error = 40.0
    night.run(10)
    night.error = 5.0
    assert night.run(300) == []


def test_guiding_far_off_with_an_idle_camera_is_quiet() -> None:
    """While the guider settles between pictures nothing is lost."""
    night = Night()
    night.error = 95.0
    assert night.run(300, camera="Idle") == []


def test_running_away_and_then_stopping_is_one_loss() -> None:
    """The phone buzzes once for it."""
    night = Night()
    night.run(60)
    night.error = 95.0
    raised = night.run(90)
    assert len(raised) == 1
    assert night.run(200, guiding=False) == raised


def test_a_session_that_aligns_the_next_target_is_no_loss() -> None:
    """2026-12-24: exposures for aligning were taken for unguided pictures."""
    night = Night()
    night.step_name = "imaging"
    assert night.run(240) == []
    night.step_name = "aligning"
    assert night.run(300, camera="Exposing (3s)", guiding=False) == []
    night.step_name = "imaging"
    assert night.run(50) == []
    assert len(night.run(20)) == 1


def test_failed_settles_raise_the_alert_and_a_good_one_ends_it() -> None:
    """The guider reads lost while its readings still come in."""
    night = Night()
    night.error = 40.0
    night.guider = "guiding"
    night.run(20)
    night.guider = "lost"

    assert night.run(4)[0].startswith("guiding_lost:")
    night.guider, night.error = "guiding", 1.0
    assert night.run(4) == []


def test_failed_settles_with_good_guiding_since_are_over() -> None:
    """A minute within the limit ends the alert, and it is not raised again."""
    night = Night()
    night.error, night.guider = 40.0, "guiding"
    night.run(20)
    night.guider = "lost"
    assert night.run(4) != []
    night.error = 1.0

    assert night.run(100) == []


def test_a_lost_star_is_still_told_after_a_minute_only() -> None:
    """No reading comes with it, unlike a failed settle."""
    night = Night()
    night.guider = "guiding"
    night.run(30)
    # PHD2 reads lost only once the star has been gone for ten seconds.
    night.run(12, guiding=False)
    night.guider = "lost"

    assert night.run(30) == []


def test_long_dithers_between_short_pictures_do_not_hide_a_loss() -> None:
    """Settling is neither a picture nor a pause between two."""
    night = Night()
    night.guider = "guiding"
    night.run(30)
    night.guiding = False
    raised: list[str] = []
    for _picture in range(8):
        night.guider = "guiding"
        raised = night.run(12, camera="Exposing (10s)")
        night.guider = "settling"
        raised = raised or night.run(46, camera="Idle")

    assert raised != []


def test_dithers_pauses_and_moves_raise_nothing() -> None:
    """Also a refocus, a meridian flip and the end of a target."""
    night = Night()
    night.guider = "guiding"
    night.run(120)
    for _dither in range(4):
        night.guider = "settling"
        assert night.run(46, camera="Idle") == []
        night.guider = "guiding"
        assert night.run(30, camera="Exposing (30s)") == []
    for step, guider in (
        ("waiting", "guiding"),
        ("focusing", None),
        ("moving", None),
        ("aligning", None),
        ("guiding", "calibrating"),
    ):
        night.step_name, night.guider = step, guider
        assert night.run(120, camera="Exposing (5s)", guiding=False) == [], step
    night.step_name, night.guider = "imaging", "guiding"
    assert night.run(120, camera="Exposing (30s)", guiding=True) == []


def _replay(name: str) -> list[str]:
    """Feed one recorded stretch of guiding to the guider and the watch.

    Parameters
    ----------
    name : `str`
        Which stretch of `guiding_settle_replay.json`.

    Returns
    -------
    raised : `list` [`str`]
        The id of every alert seen.
    """
    events = json.loads((Path(__file__).parent / "guiding_settle_replay.json").read_text())[name]
    night = Night()
    tracker = GuideStateTracker()
    start, raised, history = night.now, [], []
    pending = list(events)
    # Ekos takes no picture while the guider settles.
    is_settling = False
    # Up to the last event: what follows the recording is not known.
    while night.now - start < events[-1][0] - events[0][0]:
        night.now += POLL_SECONDS
        while pending and pending[0][0] - events[0][0] <= night.now - start:
            moment, event, *value = pending.pop(0)
            at = start + moment - events[0][0]
            tracker.observe({"Event": event, "Status": value[0] if value else 0}, at)
            if event in ("SettleBegin", "SettleDone"):
                is_settling = event == "SettleBegin"
            if event == "GuideStep":
                history.append({"time": at, "dra": value[0], "ddec": 0.0})
        night.watch.observe(
            {
                "camera_status": "Idle" if is_settling else "Exposing (5s)",
                "tracking_status": "Tracking",
                "guiding_history": history[-100:],
                "guiding_state": tracker.state(night.now),
            },
            None,
        )
        raised += [alert["id"] for alert in night.watch.alerts() if alert["id"] not in raised]
    return raised


def test_the_recorded_runaway_star_is_told() -> None:
    """Three dithers failed to settle as the star ran over 100 pixels away."""
    assert _replay("far_off") != []


def test_the_recorded_run_with_a_fresh_calibration_is_quiet() -> None:
    """Every dither settled."""
    assert _replay("fresh_calibration") == []
