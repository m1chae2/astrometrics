"""Purpose: Check that the app's system state is sent only when it changes.

Description: `AstrometricsService.update_telescope_state` and
`update_health_metrics` are called every two seconds. They must send the
``system_state_update`` event only when the merged state differs, and a new
window must still get the full state from `get_state`.
"""

from unittest.mock import MagicMock

from backend.services.infrastructure.astrometrics_service import AstrometricsService


def _service() -> tuple[AstrometricsService, MagicMock]:
    """Build the service with its broadcast replaced by a counter.

    Returns
    -------
    built : `tuple` [`AstrometricsService`, `MagicMock`]
        The service and the mock that records each broadcast.
    """
    service = AstrometricsService(socket_manager=None)
    broadcast = MagicMock()
    service._broadcast_event = broadcast
    return service, broadcast


def test_an_unchanged_telescope_update_is_not_sent() -> None:
    """The same values twice send one event, and a new value sends another."""
    service, broadcast = _service()

    service.update_telescope_state({"ra": "01 00 00", "alignment_attempts": [1, 2]})
    service.update_telescope_state({"ra": "01 00 00", "alignment_attempts": [1, 2]})
    assert broadcast.call_count == 1

    service.update_telescope_state({"ra": "02 00 00"})
    assert broadcast.call_count == 2
    assert broadcast.call_args.args[1]["telescope"]["ra"] == "02 00 00"


def test_an_unchanged_health_update_is_not_sent() -> None:
    """The same metrics twice send one event; a changed one sends another."""
    service, broadcast = _service()

    service.update_health_metrics("indi", {"status": "Connected"})
    service.update_health_metrics("indi", {"status": "Connected"})
    assert broadcast.call_count == 1

    service.update_health_metrics("indi", {"status": "Disconnected"})
    assert broadcast.call_count == 2


def test_a_new_window_still_gets_the_full_state() -> None:
    """`get_state` returns the whole kept state, whatever was sent."""
    service, _ = _service()
    service.update_telescope_state({"ra": "03 00 00"})

    state = service.get_state()

    assert state["telescope"]["ra"] == "03 00 00"
    assert set(state) == {"telescope", "processing", "health", "library", "alerts", "session"}


def test_an_unchanged_library_status_is_not_sent() -> None:
    """The same claim status twice sends one event; a change sends one."""
    service, broadcast = _service()
    held = {"read_only": True, "holder_process_id": 42, "holder_command": "python stack.py"}

    service.update_library_status(held)
    service.update_library_status(dict(held))
    assert broadcast.call_count == 1
    assert broadcast.call_args.args[1]["library"] == held

    service.update_library_status({"read_only": False, "holder_process_id": None, "holder_command": ""})
    assert broadcast.call_count == 2
    assert service.get_state()["library"]["read_only"] is False


def test_a_library_change_sends_the_library_changed_event() -> None:
    """The event carries the kind of data and the reason."""
    service, broadcast = _service()

    service.broadcast_library_changed("targets", "target:update")

    broadcast.assert_called_once_with("library:changed", {"domain": "targets", "reason": "target:update"})


def test_the_filter_starts_out_unknown() -> None:
    """Before the telescope answers, no filter is named."""
    service, _ = _service()

    assert service.get_state()["telescope"]["filter"] is None
