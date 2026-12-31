"""Purpose: Test centering the mount with Ekos's alignment tool.

Description: The fake Ekos of the session tests answers, with an alignment
tool added here. Its status numbers and answers are those of KStars 3.8.6.
The app's clock for waiting is replaced, so no test waits.
``simulator/test/test_ekos_align_live.py`` does the same with the real one.
"""

import time
from collections.abc import Callable, Sequence
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import SkyPosition, Target
from astrometricslib.exceptions import (
    ConflictError,
    HardwareError,
    InvalidArgumentError,
    PermissionDeniedError,
)
from wayfindinglib.drivers.ekos.dbus_client import Call, Reply
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.observation.execution import ekos_align
from wayfindinglib.observation.execution.test.test_ekos_session import Rig, rig
from wayfindinglib.observatory.control import hardware_operations

__all__ = ["rig"]

TARGET = SkyPosition(ra_deg=150.0, dec_deg=60.0)
ARCSEC = 1.0 / 3600.0

WORKS, SLEWS, IS_DONE, FAILED, ABORTED = 4, 7, 1, 2, 3
"""Ekos's numbers for what its alignment tool does."""


def off_by(ra_arcsec: float, dec_arcsec: float) -> list[float]:
    """Give Ekos's answer for a picture beside the target.

    Returns
    -------
    solution : `list` [`float`]
        The orientation, right ascension and declination in degrees. At
        60 degrees north an arcsecond on the sky is two of right ascension.
    """
    return [180.0, TARGET.ra_deg + 2.0 * ra_arcsec * ARCSEC, TARGET.dec_deg + dec_arcsec * ARCSEC]


class AlignTool:
    """Ekos's alignment tool in front of the fake Ekos."""

    def __init__(self, rig: Rig) -> None:
        """Start at rest, with nothing solved yet."""
        self.rig = rig
        self.context = rig.observatory._context
        self.status = 0
        self.solution = [-1e6, -1e6, -1e6]
        self.script: list[list[tuple[int, list[float] | None]]] = []
        """For each start, what each look finds."""
        self.steps: list[tuple[int, list[float] | None]] = []
        self.asked: list[str] = []
        self.on_look: Callable[[], object] = lambda: None
        self.tracking = "Tracking"
        self.reason = 0
        """Why the last alignment failed, once its looks are over."""
        self.sent: list[str] = []
        self._others = rig.ekos.run
        rig.ekos.run = self.run

    def run(self, calls: Sequence[Call]) -> list[Reply]:
        """Answer the alignment tool's calls, and pass the others on.

        Returns
        -------
        replies : `list` [`Reply`]
            One for each call.
        """
        return [self._answer(call) for call in calls]

    def _answer(self, call: Call) -> Reply:
        """Answer one call.

        Returns
        -------
        reply : `Reply`
            The answer.
        """
        if call.method == "getOption" and call.arguments[0] == "AlignAccuracyThreshold":
            return Reply(ok=True, values=[{"type": "u", "data": 60}])
        if not call.path.endswith("/Align"):
            return self._others([call])[0]
        if call.method == "Get" and call.arguments[1] == "status":
            if self.steps:
                self.status, solution = self.steps.pop(0)
                self.solution = solution or self.solution
                self.on_look()
            return Reply(ok=True, values=[{"type": "i", "data": self.status}])
        if call.method == "Get":
            return Reply(ok=True, values=[{"type": "as", "data": ["06:00 Solver failed."]}])
        if call.method == "lastFailReason":
            return Reply(ok=True, values=[0 if self.steps else self.reason])
        if call.method == "getSolutionResult":
            return Reply(ok=True, values=[self.solution])
        self.asked.append(" ".join([call.method, *call.arguments]))
        if call.method == "captureAndSolve":
            if not self.script:
                return Reply(ok=True, values=[False])
            self.steps = self.script.pop(0)
            return Reply(ok=True, values=[True])
        if call.method == "abort":
            self.steps, self.status = [], ABORTED
        return Reply(ok=True)

    def center(self, **options: Any) -> None:
        """Center, as the public call does."""
        self.rig.observatory.mount.slew(Target(id="M 81"), center=True, **options)

    def rows(self) -> list[tuple]:
        """Read what was stored.

        Returns
        -------
        rows : `list` [`tuple`]
            The status, both offsets and the error of each try, in
            arcseconds, oldest first.
        """
        names = ("status", "delta_ra_arcsec", "delta_dec_arcsec", "pointing_error_arcsec")
        found = self.context.records.get_session_alignment_attempts(None, limit=None)
        return [
            tuple(value if isinstance(value, str | None) else round(value) for value in map(row.get, names))
            for row in sorted(found, key=lambda row: row["timestamp"])
        ]


@pytest.fixture
def tool(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> AlignTool:
    """Give a connected telescope with no night.

    Returns
    -------
    tool : `AlignTool`
        The alignment tool.
    """
    rig.allow(
        ObservatoryCapability.MOUNT_CONTROL,
        ObservatoryCapability.CAPTURE_ORCHESTRATION,
        ObservatoryCapability.PLATE_SOLVE_ALIGNMENT,
    )
    align = AlignTool(rig)

    def stop_mount(context: Any) -> None:
        """Count a stop, as the real one does."""
        context.motion_stop.set()
        context.mount_commands += 1
        align.sent.append("stop")

    monkeypatch.setattr(hardware_operations, "resolve_destination", lambda *_: TARGET)
    monkeypatch.setattr(hardware_operations, "slew", lambda *_, **options: align.sent.append("slew"))
    monkeypatch.setattr(hardware_operations, "wait_for_slew_end", lambda *_, **_options: True)
    monkeypatch.setattr(hardware_operations, "stop_mount", stop_mount)
    monkeypatch.setattr(
        hardware_operations, "mount_status", lambda _context: SimpleNamespace(tracking_status=align.tracking)
    )
    seconds = iter(range(1_000_000))
    clock = SimpleNamespace(
        monotonic=lambda: next(seconds) * 0.5, sleep=lambda _seconds: None, time=time.time
    )
    monkeypatch.setattr(ekos_align, "time", clock)
    return align


def test_ekos_centers_and_each_try_is_a_row(tool: AlignTool) -> None:
    """The offset runs from the target to where the picture points."""
    tool.script = [
        [
            (WORKS, None),
            (WORKS, off_by(-900.0, 300.0)),
            (SLEWS, None),
            (WORKS, None),
            (IS_DONE, off_by(3.0, -4.0)),
        ]
    ]

    tool.center()

    assert tool.sent == ["slew"]
    assert tool.asked[:3] == [
        "setTargetCoords 10.000000000 60.000000000",
        "setSolverAction 1",
        "captureAndSolve",
    ]
    status, ra, dec, total = tool.rows()[0]
    assert (status, dec) == ("warning", 300)
    assert ra == pytest.approx(-900, abs=2)
    assert total == pytest.approx(948, abs=3)
    assert tool.rows()[1] == ("aligned", 3, -4, 5)
    # Ekos keeps its settings. Only those that the app always wants change.
    changed = [line for line in tool.rig.ekos.log if line.startswith("set ")]
    assert changed == [
        "set AstrometryUseRotator=false",
        "set PreemptiveShutdown=false",
        "set SaveFailedAlignImages=true",
        "set StopEkosAfterShutdown=false",
    ]


def test_ekos_decides_what_is_near_enough(tool: AlignTool) -> None:
    """55 arcseconds are within its limit of 60."""
    tool.script = [[(WORKS, off_by(0.0, 55.0)), (IS_DONE, None)]]

    tool.center()

    assert tool.rows() == [("aligned", 0, 55, 55)]


def test_the_same_solution_again_counts(tool: AlignTool) -> None:
    """The mount already stood on the target, so nothing new shows."""
    tool.solution = off_by(1.0, 1.0)
    tool.script = [[(WORKS, None), (IS_DONE, None)]]

    tool.center()

    assert tool.rows() == [("aligned", 1, 1, 1)]


def test_the_tries_are_counted_and_then_ekos_is_ended(tool: AlignTool) -> None:
    """Two pictures were allowed, and both are far off."""
    tool.script = [[(WORKS, off_by(0.0, 100.0 + place)) for place in range(9)]]

    with pytest.raises(HardwareError, match="could not center"):
        tool.center(max_iterations=2)

    assert [row[0] for row in tool.rows()] == ["warning", "warning"]
    assert "abort" in tool.asked


def test_a_picture_without_stars_is_a_failed_row_and_tried_again(
    tool: AlignTool, caplog: pytest.LogCaptureFixture
) -> None:
    """Ekos's own words go to the log."""
    tool.script = [[(WORKS, None), (FAILED, None)], [(WORKS, None), (IS_DONE, off_by(0.0, 9.0))]]

    tool.center()

    assert tool.rows() == [("failed", None, None, None), ("aligned", 0, 9, 9)]
    assert "Solver failed." in caplog.text


def test_no_picture_at_all_uses_up_the_tries(tool: AlignTool) -> None:
    """Such as with a camera that is not connected."""
    with pytest.raises(HardwareError):
        tool.center(max_iterations=3)

    assert tool.asked.count("captureAndSolve") == 3
    assert {row[0] for row in tool.rows()} == {"failed"}


def test_a_stop_ends_ekos_at_once(tool: AlignTool) -> None:
    """The mount got its stop directly, and is not stopped twice."""
    tool.script = [[(WORKS, None)] * 50]
    tool.on_look = lambda: len(tool.steps) == 40 and tool.rig.observatory.mount.stop()

    tool.center()

    assert "abort" in tool.asked
    assert tool.sent == ["slew", "stop"]
    assert tool.rows() == []


def test_a_slew_that_ekos_sent_after_the_stop_is_stopped_too(tool: AlignTool) -> None:
    """Its own abort does not end it."""
    tool.script = [[(WORKS, None)] * 50]
    tool.tracking = "Slewing"
    tool.on_look = lambda: len(tool.steps) == 40 and tool.rig.observatory.mount.stop()

    tool.center()

    assert tool.sent == ["slew", "stop", "stop"]


def test_a_park_ends_ekos_and_goes_on(tool: AlignTool) -> None:
    """The mount moves to its park position, so it is not stopped."""
    tool.script = [[(WORKS, None)] * 50]
    tool.tracking = "Slewing"
    tool.on_look = lambda: len(tool.steps) == 40 and tool.context.motion_stop.set(by_park=True)

    tool.center()

    assert "abort" in tool.asked
    assert tool.sent == ["slew"]


def test_a_mount_that_was_stopped_for_the_horizon_is_not_slewed_again(tool: AlignTool) -> None:
    """Ekos would only try again."""
    tool.script = [[(WORKS, None)] * 50]
    stop = SimpleNamespace(at_unix=time.time() + 60.0)
    tool.context._driver = SimpleNamespace(last_safety_stop=lambda: stop)

    with pytest.raises(HardwareError, match="too low"):
        tool.center()

    assert "abort" in tool.asked


def test_an_alignment_ended_in_ekos_is_not_started_again(tool: AlignTool) -> None:
    """Somebody pressed Stop there."""
    tool.script = [[(WORKS, None), (ABORTED, None)], [(IS_DONE, off_by(0.0, 1.0))]]

    with pytest.raises(HardwareError, match="stopped in the telescope"):
        tool.center()

    assert len(tool.script) == 1


def test_ekos_that_hangs_is_ended(tool: AlignTool) -> None:
    """One try has a time limit."""
    tool.script = [[(WORKS, None)] * 5000]

    with pytest.raises(HardwareError):
        tool.center(max_iterations=1)

    assert tool.rows() == [("failed", None, None, None)]
    assert "abort" in tool.asked


@pytest.mark.parametrize(
    ("change", "words"),
    [
        (lambda tool: setattr(tool.rig.ekos, "open", False), "Open the observing software"),
        (lambda tool: setattr(tool.rig.ekos, "status", 2), "running a night"),
        (lambda tool: setattr(tool.rig.ekos, "queue_status", "Running"), "taking pictures"),
        (lambda tool: setattr(tool, "status", WORKS), "aligning already"),
    ],
)
def test_it_does_not_disturb_other_work(
    tool: AlignTool, change: Callable[[AlignTool], None], words: str
) -> None:
    """Nothing moves."""
    change(tool)

    with pytest.raises(ConflictError, match=words):
        tool.center()

    assert tool.sent == []
    assert tool.asked == []


def test_monitor_mode_and_the_sun_are_refused(tool: AlignTool) -> None:
    """Before anything is asked of Ekos."""
    with pytest.raises(InvalidArgumentError, match="by hand"):
        tool.rig.observatory.mount.slew(Target(id="Sun"), center=True)
    with pytest.raises(InvalidArgumentError, match="center=True"):
        tool.rig.observatory.mount.slew(Target(id="M 81"), max_iterations=2)
    tool.rig.allow()
    with pytest.raises(PermissionDeniedError):
        tool.center()
    assert (tool.asked, tool.sent) == ([], [])


def test_a_picture_without_any_star_ends_the_try(tool: AlignTool) -> None:
    """Ekos goes on saying that it works, and only gives a reason."""
    tool.script = [[(WORKS, None), (WORKS, None)]]
    tool.reason = 15

    with pytest.raises(HardwareError):
        tool.center(max_iterations=1)

    assert tool.rows() == [("failed", None, None, None)]
    assert "abort" in tool.asked


def test_a_try_that_ended_so_does_not_hold_up_the_next(tool: AlignTool) -> None:
    """Its status still says that it works."""
    tool.status, tool.reason = WORKS, 15
    tool.script = [[(WORKS, None), (IS_DONE, off_by(0.0, 2.0))]]

    tool.center()

    assert tool.rows() == [("aligned", 0, 2, 2)]


def test_the_run_is_marked_so_that_its_syncs_are_not_stored_twice(tool: AlignTool) -> None:
    """The mark is open while Ekos works, and closed after it."""
    ends: list[float] = []
    tool.script = [[(WORKS, None), (IS_DONE, off_by(0.0, 1.0))]]
    tool.on_look = lambda: ends.append(tool.context.own_alignment[1])

    tool.center()

    assert ends == [float("inf")] * 2
    assert tool.context.own_alignment[1] <= time.time()
