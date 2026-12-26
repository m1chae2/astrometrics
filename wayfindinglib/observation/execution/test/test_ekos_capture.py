"""Purpose: Test the pictures taken with Ekos outside a night.

Description: Ekos is the stand-in of `test_ekos_session`. Here it takes a
picture at each look, and saves it unless the test says otherwise.
"""

import threading
import time
from collections.abc import Sequence
from types import SimpleNamespace

import pytest

from astrometricslib.exceptions import ConflictError, ExternalServiceError, HardwareError, NotFoundError
from wayfindinglib.drivers.ekos.dbus_client import Call, Reply
from wayfindinglib.models.planning.observation import DitherConfig
from wayfindinglib.models.policy.delegation import ObservatoryCapability
from wayfindinglib.models.session.capture_result import CaptureResult
from wayfindinglib.observation.execution import ekos_capture
from wayfindinglib.observation.execution.test.test_ekos_session import Rig, rig
from wayfindinglib.observatory.control import hardware_operations

__all__ = ["rig"]

SEQUENCE = "/home/stellarmate/Pictures/.astrometrics-plans/capture.esq"


class Camera:
    """Has the stand-in for Ekos take pictures."""

    def __init__(self, rig: Rig) -> None:
        """Take over the capture tool's answers."""
        self.ekos = rig.ekos
        self.taken = self.unsaved = 0
        self.breaks_at: int | None = None
        self.holds = False
        self.fails = 0
        self._run = rig.ekos.run
        rig.ekos.run = self.run
        rig.ekos.count_pictures = lambda pictures, send_id: max(0, self.taken - self.unsaved)

    def run(self, calls: Sequence[Call]) -> list[Reply]:
        """Answer, and take one more picture at each look.

        Returns
        -------
        replies : `list` [`Reply`]
            One for each call.

        Raises
        ------
        ExternalServiceError
            While the link is down.
        """
        looks = any(call.method == "getJobImageProgress" for call in calls)
        if looks and self.fails:
            self.fails -= 1
            raise ExternalServiceError("no route", report="status")
        if looks and self.ekos.queue_status == "Running" and not self.holds:
            self.taken += 1
            if self.taken == self.breaks_at:
                self.taken -= 1
                self.ekos.queue_status = "Aborted"
            elif f"<Count>{self.taken}</Count>" in self.ekos.files[SEQUENCE]:
                self.ekos.queue_status = "Complete"
        replies = self._run([
            Call("x", "/org", "x", "NameHasOwner")
            if call.method == "getJobImageProgress" or call.arguments[-1:] == ("logText",)
            else call
            for call in calls
        ])
        for place, call in enumerate(calls):
            if call.method == "getJobImageProgress":
                replies[place] = Reply(ok=True, values=[self.taken])
            elif call.arguments[-1:] == ("logText",):
                lines = ["2026-12-25T21:00:00 Capture failed. Check INDI Control Panel.", "older"]
                replies[place] = Reply(ok=True, values=[{"type": "as", "data": lines}])
        return replies


@pytest.fixture
def camera(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> Camera:
    """Point the telescope at a target of the library, with a camera.

    Returns
    -------
    camera : `Camera`
        What Ekos's camera does.
    """
    monkeypatch.setattr(ekos_capture, "_POLL_SECONDS", 0.01)
    monkeypatch.setattr(ekos_capture, "_SAVE_SECONDS", 0.05)
    mount = SimpleNamespace(ra_deg=283.4, dec_deg=33.0)
    monkeypatch.setattr(hardware_operations, "mount_status", lambda context: mount)
    whole_query = rig.library.targets.query

    def query(**asked: object) -> object:
        """Find the target in view, or answer as before.

        Returns
        -------
        found : `object`
            The targets.
        """
        return [SimpleNamespace(id="M 57")] if "near" in asked else whole_query(**asked)

    monkeypatch.setattr(rig.library.targets, "query", query)
    monkeypatch.setattr(
        hardware_operations, "abort_exposure", lambda context: pytest.fail("Ekos has the camera, not the app")
    )
    return Camera(rig)


def _capture(rig: Rig, *arguments: object, **options: object) -> CaptureResult:
    """Start a capture.

    Returns
    -------
    result : `CaptureResult`
        What it says.
    """
    return rig.observatory.imaging.capture(*arguments, **options)


def test_ekos_takes_the_pictures_and_they_count_once_saved(rig: Rig, camera: Camera) -> None:
    """Nothing moves the mount, and the wheel's own filter name is sent."""
    result = _capture(rig, 30.0, count=3, filter="Luminance", delay_s=2.0)

    assert (result.frames_captured, result.filter_name, result.stopped) == (3, "Luminance", False)
    sequence = rig.ekos.files[SEQUENCE]
    assert "<Exposure>30</Exposure>" in sequence
    assert "<Filter>Luminance</Filter><Type>Light</Type><Count>3</Count><Delay>2</Delay>" in sequence
    commands = [entry for entry in rig.ekos.log if not entry.startswith("Capture.get")]
    assert commands == ["Capture.clearSequenceQueue", "Capture.loadSequenceQueue", "Capture.start"]


def test_without_a_filter_the_wheel_stays(rig: Rig, camera: Camera) -> None:
    """The row names none."""
    assert _capture(rig, 1.0).filter_name is None
    assert "<Filter>" not in rig.ekos.files[SEQUENCE]


def test_a_capture_that_ekos_gives_up_fails_and_says_why(rig: Rig, camera: Camera) -> None:
    """A camera error or a full disk never looks like success."""
    camera.breaks_at = 2

    with pytest.raises(HardwareError, match=r"after 1 of 3 pictures\. It says: Capture failed\."):
        _capture(rig, 30.0, count=3)

    assert rig.ekos.log[-1] == "Capture.clearSequenceQueue"
    assert not rig.observatory._context.capture_runs.is_running()


def test_pictures_that_are_not_on_the_telescope_do_not_count(rig: Rig, camera: Camera) -> None:
    """Ekos says that it is done, and one is missing."""
    camera.unsaved = 1

    with pytest.raises(HardwareError, match="Only 2 of 3 pictures were saved"):
        _capture(rig, 30.0, count=3)


def test_a_short_loss_of_the_link_is_waited_out(
    rig: Rig, camera: Camera, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A long one is an error, and Ekos is left to go on."""
    camera.fails = 3
    assert _capture(rig, 30.0, count=2).frames_captured == 2

    monkeypatch.setattr(ekos_capture, "_LINK_SECONDS", 0.05)
    camera.taken, camera.fails = 0, 1000
    rig.ekos.log.clear()
    with pytest.raises(HardwareError, match="out of reach"):
        _capture(rig, 30.0, count=2)
    assert "Capture.abort" not in rig.ekos.log


def test_stop_ends_it_and_keeps_what_was_saved(rig: Rig, camera: Camera) -> None:
    """The app tells Ekos, not the camera, and takes its row out."""
    camera.taken, camera.holds = 1, True
    results: list[CaptureResult] = []
    thread = threading.Thread(target=lambda: results.append(_capture(rig, 30.0, count=5)))
    thread.start()
    deadline = time.monotonic() + 5.0
    while "Capture.start" not in rig.ekos.log and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.05)
    with pytest.raises(ConflictError, match="taking pictures"):
        rig.observatory.start(rig.tonight())

    rig.observatory.imaging.stop()
    thread.join(timeout=5.0)

    assert (results[0].stopped, results[0].frames_captured) == (True, 1)
    assert rig.ekos.log[-2:] == ["Capture.abort", "Capture.clearSequenceQueue"]


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"open": False}, "Open the observing software"),
        ({"indi_status": 0}, "Connect the equipment"),
        ({"status": 2}, "running a night"),
        ({"queue_status": "Running"}, "taking pictures already"),
    ],
)
def test_it_never_starts_in_the_way_of_something(
    rig: Rig, camera: Camera, change: dict[str, object], why: str
) -> None:
    """Nor falls back to an exposure that would be lost."""
    for name, value in change.items():
        setattr(rig.ekos, name, value)

    with pytest.raises(ConflictError, match=why):
        _capture(rig, 1.0)

    assert SEQUENCE not in rig.ekos.files


def test_it_needs_a_target_and_a_filter_that_are_there(
    rig: Rig, camera: Camera, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pictures would else have no folder, or the wrong light."""
    with pytest.raises(NotFoundError, match="no filter Purple"):
        _capture(rig, 1.0, filter="Purple")
    monkeypatch.setattr(rig.library.targets, "query", lambda **_asked: [])
    with pytest.raises(ConflictError, match="no target of your library"):
        _capture(rig, 1.0)


@pytest.mark.parametrize("app_state", ["Guiding", "Stopped"])
def test_a_dither_needs_the_guider(
    rig: Rig, camera: Camera, monkeypatch: pytest.MonkeyPatch, app_state: str
) -> None:
    """Ekos dithers through it, with the settings of a night, given back."""
    context = rig.observatory._context
    rig.allow(*ObservatoryCapability)
    monkeypatch.setattr(ekos_capture, "_is_guiding", lambda _context: app_state == "Guiding")
    monkeypatch.setattr(ekos_capture.ekos_dither, "guide_pixels", lambda _context, pixels: 1.5)
    monkeypatch.setattr(ekos_capture.imaging_capture, "dither_pulses_ms", lambda _context, _config: 100.0)
    dither = DitherConfig(enabled=True, every_n_frames=2, pixels=5.0)
    if app_state != "Guiding":
        with pytest.raises(ConflictError, match="Start guiding first"):
            _capture(rig, 1.0, count=4, dither=dither)
        return

    _capture(rig, 1.0, count=4, dither=dither)

    assert "<GuideDitherPerJob>2</GuideDitherPerJob>" in rig.ekos.files[SEQUENCE]
    assert "set DitherEnabled=true" in rig.ekos.log
    assert "set DitherFrames=2" in rig.ekos.log
    assert context.night_session.dither_checked is False
    rig.state()
    assert rig.ekos.options["DitherEnabled"] is False
    assert rig.ekos.options["DitherFrames"] == 5


def test_without_ekos_a_picture_is_refused(rig: Rig, camera: Camera, monkeypatch: pytest.MonkeyPatch) -> None:
    """The built-in test telescope takes no pictures of its own."""
    monkeypatch.setattr(ekos_capture, "transport_for", lambda _context: None)

    with pytest.raises(ExternalServiceError, match="cannot be reached"):
        _capture(rig, 1.0)
