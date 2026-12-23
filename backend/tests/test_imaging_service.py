"""Purpose: Unit tests for the backend's thin ImagingService.

Description: The capture and its stop are in the wayfinding library
(`wayfindinglib/tasks/control_tasks/test/test_imaging_capture.py`). The
backend runs `observatory.imaging.capture` on a thread and waits for its job
or its refusal. The tests use a stand-in `observatory.imaging` and check that
a refused capture raises, that a started one gives its job's id at once, that
a stop asks no device first, and that the stop is declared and registered.
"""

import threading
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib.exceptions import PermissionDeniedError
from astrometricslib.jobs import registered_job
from backend import public_interface
from backend.routers import rpc_router
from backend.services.observatory.imaging_service import ImagingService


class _Imaging:
    """A stand-in `observatory.imaging` that records what it is asked."""

    def __init__(self, refusal: Exception | None = None) -> None:
        """Choose whether a capture is refused."""
        self.refusal = refusal
        self.stops = 0
        self.captures: list[tuple[float, dict[str, Any]]] = []
        self.finish = threading.Event()

    def stop(self) -> None:
        """Count a stop."""
        self.stops += 1

    def capture(self, exposure_s: float, **options: Any) -> None:
        """Refuse, or run as a job until `finish` is set."""
        if self.refusal is not None:
            raise self.refusal
        self.captures.append((exposure_s, options))
        with registered_job(job_type="capture", target_id="capture"):
            self.finish.wait(10.0)


def _service(imaging: _Imaging) -> ImagingService:
    """Build the service over a stand-in observatory.

    Returns
    -------
    service : `ImagingService`
        A service whose library calls go to `imaging`. Asking the observatory
        for its status fails.
    """
    return ImagingService(SimpleNamespace(imaging=imaging))


def test_stop_capture_hands_the_stop_to_the_library_and_asks_nothing_first() -> None:
    """A running capture is stopped, with no device or database read."""
    imaging = _Imaging()
    service = _service(imaging)
    service.capture_sequence("M 31", 10.0, 3)
    try:
        assert service.stop_capture() is True
        assert imaging.stops == 1
    finally:
        imaging.finish.set()


def test_stop_capture_with_nothing_running_returns_false() -> None:
    """Stopping nothing is not an error, and the library still hears it."""
    imaging = _Imaging()
    assert _service(imaging).stop_capture() is False
    assert imaging.stops == 1


def test_the_stop_method_is_registered_and_declared() -> None:
    """`imaging:stop_capture` is in the RPC table and the public interface."""
    assert rpc_router._HANDLERS["imaging:stop_capture"] == ("imaging_service", "stop_capture")
    assert "imaging:stop_capture" in public_interface.RPC_METHODS


def test_a_refused_capture_raises_and_leaves_no_job() -> None:
    """Monitor mode's refusal reaches the caller as an error at once."""
    refusal = PermissionDeniedError("CAPTURE_ORCHESTRATION is not AUTHORITATIVE")
    with pytest.raises(PermissionDeniedError):
        _service(_Imaging(refusal)).capture_sequence("M 31", 10.0, 3)


def test_a_started_capture_gives_its_job_id_while_it_runs() -> None:
    """The call returns with the library's own job, not at the end."""
    imaging = _Imaging()
    try:
        job_id = _service(imaging).capture_sequence("M 31", 10.0, 3, filter_name="L", dither=True)
        assert job_id
        assert not imaging.finish.is_set()
        ((exposure_s, options),) = imaging.captures
        assert (exposure_s, options["count"], options["filter"]) == (10.0, 3, "L")
        assert options["dither"].enabled is True
    finally:
        imaging.finish.set()
