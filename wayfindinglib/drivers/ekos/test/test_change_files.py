"""Purpose: Test the scripts that change the plan of a running night.

Description: The scripts run here with a stand-in ``busctl`` and ``sleep``
on the path, so nothing is sent anywhere and nothing waits. The stand-in
``busctl`` keeps the scheduler's state in a file and notes each call. Whether
Ekos behaves like it needs the full simulator.
"""

import os
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import time
from pathlib import Path

import pytest

from wayfindinglib.drivers.ekos.change_files import (
    HOLD_S,
    withdraw_files,
    write_apply_script,
    write_between_script,
)
from wayfindinglib.drivers.ekos.dawn_files import write_dawn_script
from wayfindinglib.drivers.ekos.scheduler_lock import free_command, owner_command, take_command

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="The script runs on the telescope computer, which is Linux."
)

_SEND = "20261002T200000_abc"
_CHANGE = f"{_SEND}-1"

_BUSCTL = """#!/bin/sh
echo "$@" >> "$STATE/calls"
case "$*" in
    *get-property*Scheduler\\ status*) echo "i $(cat "$STATE/scheduler")" ;;
    *get-property*currentJobName*) cat "$STATE/job" ;;
    *get-property*parkStatus*) echo "i 1" ;;
    *get-property*) echo "i 0" ;;
    *Scheduler\\ stop*) echo 0 > "$STATE/scheduler" ;;
    *loadScheduler*) if [ -e "$STATE/refuses" ] && [ ! -e "$STATE/loaded" ]; then
                         : > "$STATE/loaded"; echo "b false"
                     else echo "b true"; fi ;;
    *Scheduler\\ start*) echo 2 > "$STATE/scheduler" ;;
esac
"""

_SLEEP = """#!/bin/sh
echo x >> "$STATE/slept"
# A job's script that waits goes on as soon as it is let.
if [ -e "$FOLDER/change-stopped" ] && [ -e "$FOLDER/change-between" ]; then
    mv "$FOLDER/change-between" "$STATE/went-on"
fi
"""


class _Telescope:
    """A stand-in for the telescope computer: folders, programs and state."""

    def __init__(self, root: Path) -> None:
        """Make the folders and the stand-in programs."""
        self.state = root / "state"
        self.folder = root / "darks"
        self.plans = root / "plans"
        programs = root / "bin"
        for folder in (self.state, self.folder, self.plans, programs):
            folder.mkdir()
        (programs / "busctl").write_text(_BUSCTL)
        (programs / "sleep").write_text(_SLEEP)
        for program in programs.iterdir():
            program.chmod(0o755)
        self.put("scheduler", "2")
        self.put("job", 's "M 106"')
        self.environment = {
            **os.environ,
            "PATH": f"{programs}{os.pathsep}{os.environ['PATH']}",
            "STATE": str(self.state),
            "FOLDER": str(self.folder),
        }
        (self.plans / "plan.esl").write_text("old list")
        (self.plans / "plan-next.esl").write_text("new list")
        (self.folder / "night-send").write_text(_SEND)

    def put(self, name: str, text: str) -> None:
        """Set one part of the stand-in state."""
        (self.state / name).write_text(text)

    def write(self, files: dict[str, str]) -> list[str]:
        """Write files as the app would.

        Returns
        -------
        paths : `list` [`str`]
            Their paths, in order.
        """
        for path, text in files.items():
            Path(path).write_text(text)
        return list(files)

    def run(self, script: str, *arguments: str) -> int:
        """Run one script to its end.

        Returns
        -------
        code : `int`
            Its exit code.
        """
        done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            ["sh", script, *arguments],  # ruff: ignore[start-process-with-partial-path]
            env=self.environment,
            check=False,
            timeout=60,
        )
        return done.returncode

    def calls(self) -> str:
        """Give the calls made.

        Returns
        -------
        calls : `str`
            One a line; empty when none.
        """
        path = self.state / "calls"
        return path.read_text() if path.exists() else ""

    def mark(self, name: str) -> str:
        """Give a mark the scripts keep.

        Returns
        -------
        text : `str`
            Empty when there is none.
        """
        path = self.folder / name
        return path.read_text().strip() if path.exists() else ""


@pytest.fixture
def telescope(tmp_path: Path) -> _Telescope:
    """Build the stand-in telescope computer.

    Returns
    -------
    telescope : `_Telescope`
        With a night running.
    """
    return _Telescope(tmp_path)


def _uptime() -> int:
    """Seconds since this computer started, as the scripts count them.

    Returns
    -------
    seconds : `int`
        Whole seconds.
    """
    return int(float(Path("/proc/uptime").read_text().split()[0]))


def _between(telescope: _Telescope) -> str:
    """Write the script that a job's end runs.

    Returns
    -------
    path : `str`
        The script.
    """
    return telescope.write(write_between_script(str(telescope.folder)))[-1]


def _apply(telescope: _Telescope, **options: object) -> str:
    """Write the script that puts a change in.

    Returns
    -------
    path : `str`
        The script.
    """
    files = write_apply_script(
        str(telescope.folder),
        change_id=_CHANGE,
        send_id=_SEND,
        plan_folder=str(telescope.plans),
        **options,
    )
    return telescope.write(files)[-1]


@pytest.mark.parametrize(
    ("change", "beat"),
    [
        (None, None),
        ("released", "now"),
        (_CHANGE, None),
        (_CHANGE, "old"),
        (_CHANGE, "not a time"),
        ("", "now"),
    ],
    ids=["no change", "called off", "no watcher", "a watcher long gone", "a broken beat", "an empty mark"],
)
def test_a_jobs_end_goes_straight_on_unless_a_change_waits_and_is_watched(
    telescope: _Telescope, change: str | None, beat: str | None
) -> None:
    """It exits at once, with success, and leaves nothing behind."""
    script = _between(telescope)
    if change is not None:
        (telescope.folder / "change").write_text(change)
    if beat is not None:
        times = {"now": str(_uptime()), "old": str(_uptime() - 600)}
        (telescope.folder / "change-alive").write_text(times.get(beat, beat))

    assert telescope.run(script) == 0

    assert not (telescope.folder / "change-between").exists()
    assert not (telescope.state / "slept").exists()


def test_a_jobs_end_goes_straight_on_with_no_folder(telescope: _Telescope) -> None:
    """A folder that is gone or cannot be read holds nothing up."""
    text = next(iter(write_between_script(str(telescope.folder / "gone")).values()))
    script = telescope.state / "between.sh"
    script.write_text(text)

    assert telescope.run(str(script)) == 0


def test_a_jobs_end_waits_no_longer_than_its_own_limit(telescope: _Telescope) -> None:
    """With a watcher that never answers, it goes on after the limit."""
    script = _between(telescope)
    (telescope.folder / "change").write_text(_CHANGE)
    (telescope.folder / "change-alive").write_text(str(_uptime()))

    assert telescope.run(script) == 0

    assert (telescope.state / "slept").read_text().count("x") == HOLD_S
    assert not (telescope.folder / "change-between").exists()


def test_the_change_goes_in_when_the_job_ends(telescope: _Telescope) -> None:
    """Ekos is stopped while the job's script waits, and gets the new list."""
    script = _apply(telescope)
    (telescope.folder / "change-between").write_text(_CHANGE)

    assert telescope.run(script) == 0

    calls = telescope.calls()
    order = [
        calls.index(word) for word in ("Scheduler stop", "removeAllJobs", "loadScheduler", "Scheduler start")
    ]
    assert order == sorted(order)
    assert (telescope.state / "went-on").exists()
    assert (telescope.plans / "plan.esl").read_text() == "new list"
    assert (telescope.plans / "plan-before.esl").read_text() == "old list"
    assert telescope.mark("change-result") == f"{_CHANGE} applied"
    assert telescope.mark("night-open") == ""
    assert not (telescope.folder / "scheduler-lock").exists()


def test_a_list_ekos_does_not_take_leaves_the_old_plan_going(telescope: _Telescope) -> None:
    """The old list is loaded and started again."""
    telescope.put("refuses", "")
    script = _apply(telescope)
    (telescope.folder / "change-between").write_text(_CHANGE)

    telescope.run(script)

    assert telescope.calls().count("loadScheduler") == 2
    assert (telescope.plans / "plan.esl").read_text() == "old list"
    assert telescope.mark("change-result") == f"{_CHANGE} failed"
    assert (telescope.state / "scheduler").read_text().strip() == "2"


def test_with_nothing_left_to_take_the_night_ends_and_parks(telescope: _Telescope) -> None:
    """Nothing is loaded; the darks wait for you."""
    (telescope.folder / "waiting").write_text(_SEND)
    script = _apply(telescope, ends_night=True)
    (telescope.folder / "change-between").write_text(_CHANGE)

    telescope.run(script)

    calls = telescope.calls()
    assert "loadScheduler" not in calls
    assert "Mount park" in calls
    assert telescope.mark("holding") == telescope.mark("here") == _SEND
    assert telescope.mark("change-result") == f"{_CHANGE} applied"


@pytest.mark.parametrize("why", ["withdrawn", "replaced", "stopped night", "no night", "dawn"])
def test_a_change_that_is_no_longer_wanted_stops_nothing(telescope: _Telescope, why: str) -> None:
    """A Stop, a newer change, an ended night or dawn leaves Ekos alone."""
    script = _apply(telescope)
    (telescope.folder / "change-between").write_text(_CHANGE)
    if why == "withdrawn":
        telescope.write(withdraw_files(str(telescope.folder)))
    if why == "replaced":
        (telescope.folder / "change").write_text(f"{_SEND}-2")
    if why == "stopped night":
        (telescope.folder / "night-send").write_text("released")
    if why == "no night":
        telescope.put("scheduler", "0")
    if why == "dawn":
        (telescope.folder / "dawn-over").write_text(_SEND)

    assert telescope.run(script) == 0

    assert "Scheduler stop" not in telescope.calls()
    assert (telescope.plans / "plan.esl").read_text() == "old list"


@pytest.mark.parametrize("holder", ["app", "dawn"])
def test_a_change_waits_for_whoever_holds_the_scheduler(telescope: _Telescope, holder: str) -> None:
    """With the app or the end at dawn holding it, nothing is stopped."""
    lock = telescope.folder / "scheduler-lock"
    lock.mkdir()
    (lock / "owner").write_text(holder)
    script = _apply(telescope)
    (telescope.folder / "change-between").write_text(_CHANGE)

    telescope.run(script)

    assert "Scheduler stop" not in telescope.calls()
    assert telescope.mark("change-result") == f"{_CHANGE} failed"
    assert (lock / "owner").read_text().strip() == holder


def test_a_night_with_no_job_under_way_takes_the_change_at_once(telescope: _Telescope) -> None:
    """Nothing can be cut short then."""
    telescope.put("job", 's ""')

    telescope.run(_apply(telescope))

    assert telescope.mark("change-result") == f"{_CHANGE} applied"


def test_the_end_at_dawn_ends_a_night_that_a_change_had_stopped(telescope: _Telescope) -> None:
    """Ekos is idle for a moment, and the night must still be parked."""
    telescope.put("scheduler", "0")
    (telescope.folder / "night-open").write_text(_SEND)
    script = telescope.write(write_dawn_script(str(telescope.folder), _SEND))[-1]

    telescope.run(script, "0")

    assert "Mount park" in telescope.calls()
    assert telescope.mark("dawn-over") == _SEND


@pytest.mark.parametrize("holder", ["app", "swap"])
def test_the_end_at_dawn_goes_on_whoever_holds_the_scheduler(telescope: _Telescope, holder: str) -> None:
    """It waits, then ends the night all the same: the dark is over."""
    lock = telescope.folder / "scheduler-lock"
    lock.mkdir()
    (lock / "owner").write_text(holder)
    script = telescope.write(write_dawn_script(str(telescope.folder), _SEND))[-1]

    telescope.run(script, "0")

    assert "Mount park" in telescope.calls()


def _shell(command: str) -> str:
    """Run a lock command.

    Returns
    -------
    output : `str`
        What it printed.
    """
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        ["sh", "-c", command],  # ruff: ignore[start-process-with-partial-path]
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    ).stdout.strip()


@pytest.mark.parametrize(
    ("first", "second"),
    [("app", "swap"), ("app", "dawn"), ("swap", "app"), ("swap", "dawn"), ("dawn", "app"), ("dawn", "swap")],
)
def test_only_one_holds_the_scheduler_at_a_time(tmp_path: Path, first: str, second: str) -> None:
    """The second gets it only once the first has given it back."""
    lock = str(tmp_path / "darks" / "scheduler-lock")

    assert _shell(take_command(lock, first)) == "taken"
    assert _shell(take_command(lock, second)) == ""
    assert _shell(owner_command(lock)) == first
    _shell(free_command(lock, second))
    assert _shell(owner_command(lock)) == first
    _shell(free_command(lock, first))
    assert _shell(owner_command(lock)) == ""
    assert _shell(take_command(lock, second)) == "taken"


def test_a_lock_left_behind_is_broken(tmp_path: Path) -> None:
    """Something that died holds it no longer than a few minutes."""
    lock = tmp_path / "scheduler-lock"
    assert _shell(take_command(str(lock), "swap")) == "taken"
    long_ago = time.time() - 3600
    os.utime(lock, (long_ago, long_ago))

    assert _shell(owner_command(str(lock))) == ""
    assert _shell(take_command(str(lock), "app")) == "taken"
