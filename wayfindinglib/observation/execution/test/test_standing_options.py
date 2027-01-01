"""Purpose: Test the options of KStars that the app always sets.

Description: The fake Ekos of the session tests answers. Each option is
looked at each time the app connects, set when it differs, and left alone
otherwise. A KStars without it, a lost link and monitor mode change nothing
else. ``simulator/test/test_ekos_align_live.py`` runs with the real KStars.
"""

import logging
from collections.abc import Sequence

import pytest

from astrometricslib.exceptions import ExternalServiceError, PermissionDeniedError
from wayfindinglib.drivers.ekos.dbus_client import Call, Reply
from wayfindinglib.observation.execution import standing_options
from wayfindinglib.observation.execution.test.test_ekos_session import Rig, rig

__all__ = ["rig"]

NAME = "SaveFailedAlignImages"
SET = f"set {NAME}=true"
STOP_NAME = "StopEkosAfterShutdown"
STOP_SET = f"set {STOP_NAME}=false"
WAIT_NAME = "PreemptiveShutdown"
ROTATOR_NAME = "AstrometryUseRotator"
ROTATOR_SET = f"set {ROTATOR_NAME}=false"


@pytest.mark.parametrize("indi_status", [0, 2])
def test_a_start_keeps_ekos_open_after_the_night(rig: Rig, indi_status: int) -> None:
    """Else Ekos disconnects the devices after its closing tasks."""
    rig.ekos.indi_status = indi_status

    rig.observatory.start(rig.tonight())

    assert rig.ekos.log.count(STOP_SET) == 1
    assert rig.ekos.log.index(STOP_SET) < rig.ekos.log.index("Scheduler.start")
    assert rig.ekos.standing[STOP_NAME] is False


@pytest.mark.parametrize("indi_status", [0, 2])
def test_a_start_keeps_the_schedule_running_through_a_wait(rig: Rig, indi_status: int) -> None:
    """Else Ekos closes down for a later target, and the night seems over."""
    rig.ekos.indi_status = indi_status

    rig.observatory.start(rig.tonight())

    assert rig.ekos.log.count(f"set {WAIT_NAME}=false") == 1
    assert rig.ekos.log.index(f"set {WAIT_NAME}=false") < rig.ekos.log.index("Scheduler.start")
    assert rig.ekos.standing[WAIT_NAME] is False


@pytest.mark.parametrize("indi_status", [0, 2])
def test_a_start_asks_for_no_camera_angle(rig: Rig, indi_status: int) -> None:
    """Else Ekos waits after each alignment for the camera to be turned."""
    rig.ekos.indi_status = indi_status

    rig.observatory.start(rig.tonight())
    rig.observatory.stop()

    assert rig.ekos.log.count(ROTATOR_SET) == 1
    assert rig.ekos.log.index(ROTATOR_SET) < rig.ekos.log.index("Scheduler.start")
    # Nothing is put back.
    assert rig.ekos.standing[ROTATOR_NAME] is False


@pytest.mark.parametrize("indi_status", [0, 2])
def test_a_start_turns_the_option_on(rig: Rig, indi_status: int) -> None:
    """Whether the app connects Ekos or finds it connected."""
    rig.ekos.indi_status = indi_status

    rig.observatory.start(rig.tonight())

    assert rig.ekos.log.count(SET) == 1
    assert rig.ekos.log.index(SET) < rig.ekos.log.index("Scheduler.start")
    assert rig.ekos.standing[NAME] is True


def test_an_option_that_is_on_is_left_alone(rig: Rig) -> None:
    """And nothing is put back later."""
    rig.ekos.standing[NAME] = True

    rig.observatory.start(rig.tonight())
    rig.observatory.stop()

    assert not [line for line in rig.ekos.log if NAME in line]
    assert rig.ekos.standing[NAME] is True


def test_monitor_mode_sets_nothing(rig: Rig) -> None:
    """The app sends nothing at all then."""
    rig.allow()

    with pytest.raises(PermissionDeniedError):
        rig.observatory.start(rig.tonight())
    rig.state()

    assert not [line for line in rig.ekos.log if NAME in line]


def _asked(rig: Rig, answer: Reply | Exception) -> list[str]:
    """Let KStars give one answer about the option.

    Returns
    -------
    asked : `list` [`str`]
        Fills with the calls about the option.
    """
    asked: list[str] = []
    others = rig.ekos.run

    def run(calls: Sequence[Call]) -> list[Reply]:
        """Answer the call about the option, and pass the others on.

        Returns
        -------
        replies : `list` [`Reply`]
            One for each call.
        """
        if calls[0].arguments[:1] != (NAME,):
            return others(calls)
        asked.append(calls[0].method)
        if isinstance(answer, Exception):
            raise answer
        return [answer]

    rig.ekos.run = run
    return asked


def test_a_kstars_without_the_option_gets_one_line_in_the_log(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    """The night starts, and it is not asked again: each time takes 10 s."""
    asked = _asked(rig, Reply(ok=False, error="Connection timed out"))
    caplog.set_level(logging.INFO)

    result = rig.observatory.start(rig.tonight())
    standing_options.turn_on(rig.observatory._context, rig.ekos)

    assert result.outcome == "ran"
    assert asked == ["getOption"]
    lines = [record for record in caplog.records if NAME in record.getMessage()]
    assert [record.levelno for record in lines] == [logging.INFO]


def test_a_lost_link_is_tried_again_at_the_next_connect(rig: Rig) -> None:
    """It says nothing about what KStars can do."""
    asked = _asked(rig, ExternalServiceError("no link"))

    standing_options.turn_on(rig.observatory._context, rig.ekos)
    standing_options.turn_on(rig.observatory._context, rig.ekos)

    assert asked == ["getOption", "getOption"]
