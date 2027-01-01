"""Purpose: Test the script that takes up the play of the mount's RA gears.

Description: The script runs here with stand-ins for ``busctl``,
``indi_getprop``, ``indi_setprop``, ``sleep`` and ``date`` on the path, so
nothing is sent anywhere and nothing waits. The stand-in ``sleep`` moves a
made-up clock, reports the mount to the script's monitoring connection, and
runs what the test wrote for that step, so a test says step by step what the
mount and Ekos do.
"""

import os
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import time
from pathlib import Path

import pytest

from wayfindinglib.drivers.ekos.play_files import write_take_up_script

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="The script runs on the telescope computer, which is Linux."
)

STEPS = "CURRENTSTEPPERS.RAStepsCurrent"
STATE = "EQUATORIAL_EOD_COORD._STATE"
START = 8_400_000
PLAY = 5040
"""30 arcminutes of a mount with 3 628 800 steps in a turn."""

_PROGRAMS = {
    # A monitoring connection stays open; the stand-in sleep writes its
    # reports. Any other question is only noted: there should be none.
    "indi_getprop": """#!/bin/sh
for argument; do
    if [ "$argument" = -m ]; then
        echo "$$" >> "$S/monitors"
        [ -f "$S/monitor_ends" ] && { mv "$S/monitor_ends" "$S/monitor_ended"; exit 2; }
        exec /bin/sleep 120
    fi
done
echo "$@" >> "$S/questions"
""",
    "indi_setprop": """#!/bin/sh
typed=
for argument; do
    case "$argument" in -s|-n) typed=1 ;; esac
    last=$argument
done
[ -n "$typed" ] || echo "$last" >> "$S/untyped"
echo "${last#Star Adventurer GTi.}" >> "$S/writes"
""",
    "busctl": """#!/bin/sh
case "$*" in
    *get-property*Guide*status*) echo "i $(cat "$S/guide")" ;;
    *get-property*axisDelta*) echo "ad 2 $(cat "$S/delta") 0.1" ;;
    *get-property*Scheduler*) echo "i $(cat "$S/scheduler")" ;;
esac
""",
    "sleep": """#!/bin/sh
whole=${1%.*}
read -r clock < "$S/clock"
read -r pace < "$S/pace"
echo $((clock + ${whole:-0} * pace)) > "$S/clock"
read -r step < "$S/step"
step=$((step + 1))
echo "$step" > "$S/step"
if [ -n "$KILL_AT" ] && [ "$1" = "$KILL_AT" ]; then kill -TERM "$PPID"; fi
# The count last: the driver says it is slewing before the counts move.
report() {
    for stream in "$DARKS"/take-up.*.stream; do
        [ -f "$stream" ] || continue
        read -r rate < "$S/TELESCOPE_SLEW_RATE"
        for name in STEPPERS.RASteps360 GEOGRAPHIC_COORD.LAT TELESCOPE_TRACK_STATE.TRACK_ON \\
            TELESCOPE_PARK.PARK HORIZONTAL_COORD.ALT TELESCOPE_MOTION_WE.MOTION_WEST \\
            "TELESCOPE_SLEW_RATE.$rate" EQUATORIAL_EOD_COORD._STATE CURRENTSTEPPERS.RAStepsCurrent; do
            value=On
            [ -f "$S/$name" ] && read -r value < "$S/$name"
            echo "Star Adventurer GTi.$name=$value" >> "$stream"
        done
    done
}
report
[ -f "$S/at_$step" ] && . "$S/at_$step"
report
# A night that goes on too long is ended, so that no test hangs.
[ "$step" -lt "$LAST_STEP" ] || { echo over > "$DARKS/night-send"; echo "end tok" > "$DARKS/take-up-go"; }
exit 0
""",
    "date": """#!/bin/sh
case "$*" in
    *%s.%N*) echo "$(cat "$S/clock").$(cat "$S/step")" ;;
    *%s*) cat "$S/clock" ;;
    *-d*) echo 2026-12-29 ;;
    *) echo "2026-12-29 22:00:00" ;;
esac
""",
}


class Telescope:
    """The made-up mount and Ekos, and the folder the script runs in."""

    def __init__(self, tmp_path: Path) -> None:
        """Track, unparked, high up, with a guider at rest."""
        self.state = tmp_path / "state"
        self.darks = tmp_path / "darks"
        self.programs = tmp_path / "bin"
        for folder in (self.state, self.darks, self.programs):
            folder.mkdir()
        for name, text in _PROGRAMS.items():
            (self.programs / name).write_text(text)
            (self.programs / name).chmod(0o755)
        self.script, text = next(iter(write_take_up_script(str(self.darks)).items()))
        Path(self.script).write_text(text)
        (self.darks / "night-send").write_text("send1")
        for name, value in {
            STEPS: START,
            STATE: "Ok",
            "STEPPERS.RASteps360": 3_628_800,
            "GEOGRAPHIC_COORD.LAT": 40,
            "TELESCOPE_TRACK_STATE.TRACK_ON": "On",
            "TELESCOPE_PARK.PARK": "Off",
            "TELESCOPE_MOTION_WE.MOTION_WEST": "Off",
            "HORIZONTAL_COORD.ALT": 45,
            "TELESCOPE_SLEW_RATE": "SLEW_MAX",
            "guide": 0,
            "delta": 0.2,
            "scheduler": 2,
            "clock": 1000,
            "pace": 1,
            "step": 0,
        }.items():
            self.set(name, value)

    def set(self, name: str, value: object) -> None:
        """Set what a stand-in answers."""
        (self.state / name).write_text(f"{value}\n")

    def at(self, step: int, **changes: object) -> None:
        """Change what the stand-ins answer from a sleep on."""
        names = {"steps": STEPS, "mount": STATE}
        with (self.state / f"at_{step}").open("a") as script:
            for name, value in changes.items():
                script.write(f'echo "{value}" > "$S/{names.get(name, name)}"\n')

    def run(self, *arguments: str, last_step: int = 30, kill_at: str = "") -> list[str]:
        """Run the script until it ends.

        Returns
        -------
        writes : `list` [`str`]
            What it set on the mount, in order.
        """
        environment = {
            **os.environ,
            "PATH": f"{self.programs}{os.pathsep}{os.environ['PATH']}",
            "S": str(self.state),
            "DARKS": str(self.darks),
            "LAST_STEP": str(last_step),
            "KILL_AT": kill_at,
        }
        arguments = arguments or ("watch", "30", "22", "7624", "send1")
        command = ["sh", self.script, *arguments]
        subprocess.run(command, env=environment, check=False, timeout=60)  # ruff: ignore[subprocess-without-shell-equals-true]
        return self.lines("writes")

    def lines(self, name: str) -> list[str]:
        """Read one of the files that the stand-ins write.

        Returns
        -------
        lines : `list` [`str`]
            None when there is no such file.
        """
        path = self.state / name
        return path.read_text().splitlines() if path.exists() else []

    def log(self) -> str:
        """Read what the script noted.

        Returns
        -------
        text : `str`
            Its log.
        """
        return (self.darks / "take-up.log").read_text()


@pytest.fixture
def telescope(tmp_path: Path) -> Telescope:
    """Give the made-up telescope.

    Returns
    -------
    telescope : `Telescope`
        At rest.
    """
    return Telescope(tmp_path)


def slew_then_guide(telescope: Telescope, *moves: int) -> None:
    """Slew by each of some steps (west positive), then start the guider."""
    step, count = 1, START
    for move in moves:
        count += move
        telescope.at(step, steps=count, mount="Busy")
        telescope.at(step + 1, mount="Ok")
        step += 2
    telescope.at(step, guide=5)


def taken(writes: list[str]) -> list[str]:
    """Pick the sizes of the take-ups.

    Returns
    -------
    sizes : `list` [`str`]
        The steps of each.
    """
    return [line.partition("=")[2] for line in writes if line.startswith("BACKLASH.BACKLASHRA")]


def is_gone(pid: str) -> bool:
    """Wait a moment for a process to end.

    Returns
    -------
    is_gone : `bool`
        Whether it did.
    """
    for _ in range(100):
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_after_a_slew_east_the_play_is_taken_up_when_guiding_starts(telescope: Telescope) -> None:
    """The driver's sequence, and everything left as it was."""
    slew_then_guide(telescope, -100_000)

    writes = telescope.run()

    assert writes == [
        f"BACKLASH.BACKLASHRA={PLAY}",
        "TELESCOPE_SLEW_RATE.1x=On",
        "USEBACKLASH.USEBACKLASHRA=Off",
        "TELESCOPE_MOTION_WE.MOTION_EAST=On",
        "USEBACKLASH.USEBACKLASHRA=On",
        "TELESCOPE_MOTION_WE.MOTION_EAST=Off",
        "USEBACKLASH.USEBACKLASHRA=Off",
        "TELESCOPE_SLEW_RATE.SLEW_MAX=On",
    ]
    assert "took up 30.0 arcmin of play" in telescope.log()
    assert telescope.lines("untyped") == []
    assert not (telescope.darks / "scheduler-lock").exists()


def test_the_mount_is_listened_to_and_never_asked(telescope: Telescope) -> None:
    """A question makes every driver send everything to everyone again."""
    telescope.run(last_step=100)

    assert telescope.lines("questions") == []
    [monitor] = telescope.lines("monitors")
    assert is_gone(monitor)
    assert not list(telescope.darks.glob("take-up.*.stream"))


def test_a_monitoring_connection_that_ended_is_opened_again(telescope: Telescope) -> None:
    """As after a restart of the INDI server. Half a minute passes first."""
    telescope.set("monitor_ends", 1)
    telescope.set("pace", 10)
    telescope.at(6, steps=START - 100_000, mount="Busy")
    telescope.at(7, mount="Ok")
    telescope.at(8, guide=5)

    writes = telescope.run()

    assert len(telescope.lines("monitors")) == 2
    assert taken(writes) == [str(PLAY)]


@pytest.mark.parametrize(
    ("moves", "sizes"),
    [
        ((100_000,), []),
        ((-100_000, 100_000), []),
        ((-100_000, 2_000), ["3040"]),
        ((100_000, -700), ["700"]),
        ((-100_000, 100), ["4940"]),
    ],
    ids=["west", "east then far west", "east then a little west", "a small east correction", "tiny west"],
)
def test_only_what_is_surely_open_is_taken_up(
    telescope: Telescope, moves: tuple[int, ...], sizes: list[str]
) -> None:
    """A move west closes as much as it turns."""
    slew_then_guide(telescope, *moves)

    assert taken(telescope.run()) == sizes


@pytest.mark.parametrize(("seconds", "sizes"), [(30, [str(PLAY)]), (80, ["3570"]), (200, [])])
def test_tracking_closes_the_gap_only_after_the_telescope_has_stopped_going_along(
    telescope: Telescope, seconds: int, sizes: list[str]
) -> None:
    """Nothing for 50 s after a slew, then 42 steps each second."""
    telescope.set("pace", 5)
    count = START - 100_000
    telescope.at(1, steps=count, mount="Busy")
    telescope.at(2, mount="Ok")
    for step in range(1, seconds // 5 + 1):
        telescope.at(2 + step, steps=count + 210 * step)
    telescope.at(3 + seconds // 5, guide=5)

    assert taken(telescope.run(last_step=seconds // 5 + 12)) == sizes


@pytest.mark.parametrize(
    ("name", "value", "why"),
    [
        ("TELESCOPE_PARK.PARK", "On", "parked"),
        ("TELESCOPE_TRACK_STATE.TRACK_ON", "Off", "does not track"),
        ("HORIZONTAL_COORD.ALT", 21.5, "too low"),
        ("TELESCOPE_MOTION_WE.MOTION_WEST", "On", "moved by hand"),
    ],
)
def test_nothing_moves_unless_the_mount_may(telescope: Telescope, name: str, value: object, why: str) -> None:
    """The reason is noted."""
    telescope.set(name, value)
    slew_then_guide(telescope, -100_000)

    assert telescope.run() == []
    assert why in telescope.log()


def test_nothing_moves_while_another_changes_the_night(telescope: Telescope) -> None:
    """The scheduler lock is held, and stays the other's."""
    lock = telescope.darks / "scheduler-lock"
    lock.mkdir()
    (lock / "owner").write_text("swap\n")
    slew_then_guide(telescope, -100_000)

    assert telescope.run(last_step=60) == []
    assert "plan is being changed" in telescope.log()
    assert (lock / "owner").read_text() == "swap\n"


def test_a_lock_that_was_left_behind_does_not_count(telescope: Telescope) -> None:
    """After three minutes it is taken to be nobody's."""
    lock = telescope.darks / "scheduler-lock"
    lock.mkdir()
    os.utime(lock, (time.time() - 600, time.time() - 600))
    slew_then_guide(telescope, -100_000)

    assert taken(telescope.run()) == [str(PLAY)]


def test_never_more_than_one_degree_whatever_is_asked(telescope: Telescope) -> None:
    """90 arcminutes asked: 60 are taken up."""
    slew_then_guide(telescope, -100_000)

    writes = telescope.run("watch", "90", "22", "7624", "send1")

    assert taken(writes) == ["10080"]


def test_a_script_stopped_on_the_way_releases_everything(telescope: Telescope) -> None:
    """Killed while the hand move runs east."""
    slew_then_guide(telescope, -100_000)

    writes = telescope.run(kill_at="0.3")

    assert writes[-3:] == [
        "TELESCOPE_MOTION_WE.MOTION_EAST=Off",
        "USEBACKLASH.USEBACKLASHRA=Off",
        "TELESCOPE_SLEW_RATE.SLEW_MAX=On",
    ]
    assert "TELESCOPE_MOTION_WE.MOTION_EAST=On" in writes
    assert is_gone(telescope.lines("monitors")[-1])


def test_a_guide_star_that_slides_away_ends_the_take_ups_for_the_night(telescope: Telescope) -> None:
    """A third of the play is 600 arcseconds."""
    slew_then_guide(telescope, -100_000)
    telescope.at(8, guide=12, delta=-650)
    telescope.at(16, guide=0)
    telescope.at(18, steps=START - 200_000, mount="Busy")
    telescope.at(19, mount="Ok")
    telescope.at(20, guide=5)

    writes = telescope.run()

    assert taken(writes) == [str(PLAY)]
    assert (telescope.darks / "take-up-off").read_text() == "2026-12-29\n"
    assert "take-ups are off tonight" in telescope.log()


def test_a_usual_guide_error_keeps_the_take_ups(telescope: Telescope) -> None:
    """A few arcseconds are no slide."""
    slew_then_guide(telescope, -100_000)
    telescope.at(8, guide=12, delta=4.5)

    telescope.run()

    assert not (telescope.darks / "take-up-off").exists()


@pytest.mark.parametrize("name", ["night-send", "dawn-over"])
def test_the_script_ends_with_its_night(telescope: Telescope, name: str) -> None:
    """A Stop or a new night changes the send; dawn marks it."""
    (telescope.darks / name).write_text("released" if name == "night-send" else "send1")
    slew_then_guide(telescope, -100_000)

    assert telescope.run() == []


def test_the_script_ends_when_the_night_is_over(telescope: Telescope) -> None:
    """The scheduler ran and has been idle for two minutes."""
    telescope.at(5, scheduler=0)

    telescope.run(last_step=140)

    assert "the night is over" in telescope.log()


def test_a_centering_takes_up_once_when_asked(telescope: Telescope) -> None:
    """It follows the slew, and reports what it did."""
    telescope.at(1, steps=START - 100_000, mount="Busy")
    telescope.at(2, mount="Ok")
    with (telescope.state / "at_4").open("w") as script:
        script.write('echo tok > "$DARKS/take-up-go"\n')

    writes = telescope.run("center", "30", "22", "7624", "tok")

    assert taken(writes) == [str(PLAY)]
    assert (telescope.darks / "take-up-ready").read_text() == "tok\n"
    assert (telescope.darks / "take-up-done").read_text() == "tok taken 30.0\n"


def test_without_a_step_count_a_centering_is_not_said_to_be_ready(telescope: Telescope) -> None:
    """The app then does not take it that its slew is followed."""
    telescope.set(STEPS, 0)

    telescope.run("center", "30", "22", "7624", "tok", last_step=10)

    assert not (telescope.darks / "take-up-ready").exists()


def test_a_centering_that_asks_for_nothing_ends_the_script(telescope: Telescope) -> None:
    """As after a stop."""
    (telescope.darks / "take-up-go").write_text("end tok")

    assert telescope.run("center", "30", "22", "7624", "tok") == []


def test_off_is_noted_for_tonight(telescope: Telescope) -> None:
    """The app's centering uses it after a picture that was off."""
    telescope.run("off", "the picture was 1800 arcsec off")

    assert (telescope.darks / "take-up-off").read_text() == "2026-12-29\n"
    assert "1800 arcsec off" in telescope.log()
