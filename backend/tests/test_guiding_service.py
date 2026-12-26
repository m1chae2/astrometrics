"""Purpose: Unit tests for the backend's thin GuidingService.

Description: The guiding itself is in the wayfinding library (see
`wayfindinglib/observatory/control/test/test_live_guiding.py`). The
backend only starts and stops the library's loop (`observatory.guiding.start`
and `stop`) and hands on the live status. The tests use a stand-in
`observatory.guiding`.
"""

from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib.exceptions import ConflictError, PermissionDeniedError
from backend.services.observatory.guiding_service import GuidingService
from wayfindinglib._internal.observatory import LiveGuidingStatus


class _Guiding:
    """A stand-in `observatory.guiding` with a loop the library would own."""

    def __init__(self, refuse: bool = False, monitor_mode: bool = False) -> None:
        """Start idle; `refuse` blocks a start, `monitor_mode` a stop."""
        self.running = False
        self.refuse = refuse
        self.monitor_mode = monitor_mode
        self.arguments: dict[str, Any] = {}

    def start(self, exposure_s: float | None = None, gain: float | None = None) -> None:
        """Start the loop, or refuse as the library does.

        Raises
        ------
        ConflictError
            If this stand-in refuses to start, or the loop already runs.
        """
        if self.refuse:
            raise ConflictError("The mount is not tracking.")
        if self.running:
            raise ConflictError("This app's guide loop is already running.")
        self.arguments = {"exposure_s": exposure_s, "gain": gain}
        self.running = True

    def stop(self) -> None:
        """End the loop, as the library does, unless in monitor mode.

        Raises
        ------
        PermissionDeniedError
            In monitor mode.
        """
        if self.monitor_mode:
            raise PermissionDeniedError("monitor mode")
        self.running = False


def _observatory(guiding: _Guiding) -> SimpleNamespace:
    """Give an observatory whose guiding is a stand-in.

    Returns
    -------
    observatory : `types.SimpleNamespace`
        With `guiding` and a `get_status` that reports whether it runs.
    """
    return SimpleNamespace(
        guiding=guiding,
        get_status=lambda parts: SimpleNamespace(
            guiding=SimpleNamespace(live=LiveGuidingStatus(is_guiding=guiding.running))
        ),
    )


def test_stop_passes_on_the_librarys_refusal_in_monitor_mode() -> None:
    """Decision U4 lives in the library; the service lets its error through."""
    guiding = _Guiding(monitor_mode=True)
    service = GuidingService(observatory_api=_observatory(guiding))

    with pytest.raises(PermissionDeniedError):
        service.stop_guiding()


def test_start_runs_the_library_loop_and_stop_ends_it() -> None:
    """Start runs the loop, a second start is refused; stop ends it."""
    guiding = _Guiding()
    service = GuidingService(observatory_api=_observatory(guiding))

    assert service.start_guiding(exposure=2.0, gain=5) is True
    assert guiding.arguments == {"exposure_s": 2.0, "gain": 5}
    assert service.start_guiding() is False
    assert service.get_status()["is_guiding"] is True

    assert service.stop_guiding() is True
    assert guiding.running is False
    assert service.get_status()["is_guiding"] is False


def test_start_reports_false_when_the_loop_refuses() -> None:
    """A loop that cannot start (mount not tracking) gives `False`."""
    service = GuidingService(observatory_api=_observatory(_Guiding(refuse=True)))

    assert service.start_guiding() is False
