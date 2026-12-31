"""Purpose: Test the background worker that refreshes the suggestions.

Description: The worker takes triggers from the measurement announcer and
the frame sync. These tests use an
autospec of the real `Planner.suggest` so a wrong argument fails. They
check that many triggers make at most one run going and one waiting, that a
failing refresh does not stop the worker, that the events carry the counts,
and that a measurement announcement and a finished sync both start a refresh.
"""

import threading
import time
from collections.abc import Callable
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import create_autospec

import pytest

from astrometricslib import Target
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import NotFoundError
from backend.public_interface import RPC_METHODS
from backend.routers.rpc_router import rpc_registry
from backend.services.infrastructure.sync_service import SyncService
from backend.services.observatory.equipment_service import EquipmentService
from backend.services.observatory.suggestion_refresh_worker import SuggestionRefreshWorker
from backend.services.processing.quality_measurement_service import QualityMeasurementService
from wayfindinglib.api.planner import Planner


class _Sockets:
    """A stand-in socket manager that records the events it is given."""

    def __init__(self) -> None:
        """Start with no events."""
        self.events: list[tuple[str, dict]] = []

    def broadcast_ui_event_sync(self, action: str, payload: dict | None = None) -> None:
        """Record one event."""
        self.events.append((action, payload or {}))


def _suggestion(key: str, revision: int = 0, status: str = "suggested") -> SimpleNamespace:
    """Build what the worker reads of an observation.

    Returns
    -------
    observation : `types.SimpleNamespace`
        The stand-in.
    """
    # A record of pictures already taken has a night.
    night = None if status in ("suggested", "dismissed", "planned") else "2026-10-24"
    return SimpleNamespace(id=key, revision=revision, status=status, night=night)


class _Planning:
    """A stand-in planner whose `suggest` is an autospec of the real one."""

    def __init__(self) -> None:
        """Start with nothing stored."""
        self.stored: list[SimpleNamespace] = []
        self.accepted: list[SimpleNamespace] = []
        self.package: SimpleNamespace | None = None
        self.suggest = create_autospec(Planner, instance=True).suggest
        self.suggest.return_value = []
        self.observations = SimpleNamespace(
            query=lambda status=None: [
                item for item in self.stored if status is None or item.status in status
            ],
            get=lambda key: next((item for item in self.accepted if item.id == key), None),
        )
        self.schedules = SimpleNamespace(
            query=lambda night, status, limit: [] if self.package is None else [self.package]
        )


def _worker(
    planning: _Planning, sockets: _Sockets | None = None, **options: float
) -> SuggestionRefreshWorker:
    """Build a worker over the planning stand-in; the catalog knows M 81.

    Returns
    -------
    worker : `SuggestionRefreshWorker`
        The worker.
    """
    targets = SimpleNamespace(get=lambda target_id: Target(id=target_id) if target_id == "M 81" else None)
    wayfinder = SimpleNamespace(planner=planning, astrometrics=SimpleNamespace(targets=targets))
    return SuggestionRefreshWorker(wayfinder, sockets, **options)


def _names(call: Any) -> list[str] | None:
    """Read the target ids of one refresh call.

    Parameters
    ----------
    call : `unittest.mock._Call`
        The call.

    Returns
    -------
    names : `list` [`str`] or `None`
        The ids of the targets refreshed, or `None` for every target.
    """
    targets = call.kwargs["targets"]
    return None if targets is None else [target.id for target in targets]


def test_many_triggers_run_one_refresh_and_one_more() -> None:
    """Triggers during a run join one queued run; two never overlap."""
    planning = _Planning()
    started = threading.Event()
    release = threading.Event()
    running = []
    peak = []

    def refresh(night: str, *, targets: list[Target] | None = None) -> list:
        """Block the first run so more triggers can pile up.

        Returns
        -------
        result : `types.SimpleNamespace`
            A result with nothing written.
        """
        running.append(1)
        peak.append(len(running))
        started.set()
        release.wait(timeout=5.0)
        running.pop()
        return []

    planning.suggest.side_effect = refresh
    worker = _worker(planning)

    worker.request(["M 81"])
    assert started.wait(timeout=5.0)
    for name in ("M 13", "M 57", "M 13", "NGC 2403"):
        worker.request([name])
    release.set()

    assert worker.wait_until_idle()
    assert planning.suggest.call_count == 2
    first, second = planning.suggest.call_args_list
    assert _names(first) == ["M 81"]
    assert _names(second) == ["M 13", "M 57", "NGC 2403"]
    assert max(peak) == 1


def test_a_request_with_no_targets_suggests_every_target_for_tonight() -> None:
    """No target names means all targets."""
    planning = _Planning()
    worker = _worker(planning)
    worker.request(None)
    assert worker.wait_until_idle()

    planning.suggest.assert_called_once_with(observing_night_id(time.time()), targets=None)


@pytest.mark.parametrize("error", [RuntimeError("boom"), NotFoundError("no library")])
def test_a_failing_refresh_is_logged_and_the_worker_goes_on(
    caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    """A raising refresh sends no event and does not stop later runs."""
    planning = _Planning()
    planning.suggest.side_effect = [error, []]
    sockets = _Sockets()
    worker = _worker(planning, sockets, retry_first_s=0.01)

    worker.request(["M 81"])
    assert worker.wait_until_idle()

    # The failed targets are tried again, without a new request.
    assert [_names(call) for call in planning.suggest.call_args_list] == [["M 81"], ["M 81"]]
    assert "The suggestion refresh failed" in caplog.text
    assert sockets.events == []


def test_a_finished_refresh_announces_the_counts_and_the_checklist() -> None:
    """The counts compare the suggestions before and after the run."""
    planning = _Planning()
    planning.stored = [_suggestion("changed"), _suggestion("gone"), _suggestion("accepted")]
    planning.package = SimpleNamespace(id="night-1", revision=3, checklist=[])

    def refresh(night: str, *, targets: list[Target] | None = None) -> SimpleNamespace:
        """Change the stored suggestions, as a run does.

        Returns
        -------
        result : `types.SimpleNamespace`
            The observations written.
        """
        planning.stored = [_suggestion("changed", 1), _suggestion("new"), _suggestion("night", 0, "complete")]
        planning.accepted = [_suggestion("accepted", 1, "planned")]
        planning.package = SimpleNamespace(id="night-1", revision=4, checklist=["flats"])
        return planning.stored[:2]

    planning.suggest.side_effect = refresh
    sockets = _Sockets()
    worker = _worker(planning, sockets)

    worker.request(["M 81"])
    assert worker.wait_until_idle()

    assert sockets.events == [
        (
            "observations:changed",
            {
                "observation_id": None,
                "target_id": None,
                "kind": "refreshed",
                "added": 1,
                "updated": 1,
                "deleted": 1,
                "recorded": 1,
                "checklist_items_added": 1,
                "deleted_observation_ids": ["gone"],
            },
        ),
        ("plan:changed", {"schedule_id": "night-1", "revision": 4, "changed": ["checklist_added"]}),
    ]


def test_darks_that_moved_onto_tonight_announce_the_plan_alone() -> None:
    """The screens read the plan again; no suggestion changed."""
    planning = _Planning()

    def refresh(night: str, *, targets: list[Target] | None = None) -> list:
        """Make tonight's schedule of the darks left over, as a run does.

        Returns
        -------
        result : `list`
            Nothing suggested.
        """
        planning.package = SimpleNamespace(id="night-2", revision=0, checklist=[], calibration=["600 s"])
        return []

    planning.suggest.side_effect = refresh
    sockets = _Sockets()
    worker = _worker(planning, sockets)

    worker.request(["M 81"])
    assert worker.wait_until_idle()

    assert sockets.events == [
        ("plan:changed", {"schedule_id": "night-2", "revision": 0, "changed": ["observations_changed"]})
    ]


def test_a_refresh_that_changed_nothing_announces_nothing() -> None:
    """Nothing written sends no event."""
    planning = _Planning()
    planning.stored = [_suggestion("same")]
    sockets = _Sockets()
    worker = _worker(planning, sockets)

    worker.request(["M 81"])
    assert worker.wait_until_idle()

    assert sockets.events == []


def test_a_measurement_announcement_asks_for_a_refresh() -> None:
    """Rows stored for a target trigger a refresh; none stored does not."""
    triggers: list[list[str]] = []
    service = QualityMeasurementService(SimpleNamespace(), _Sockets(), suggestion_trigger=triggers.append)

    service.announce_summaries([
        {"target_id": "M 81", "frames_measured": 3, "observing_night_ids": []},
        {"target_id": "M 13", "frames_measured": 0, "observing_night_ids": []},
    ])

    assert triggers == [["M 81"]]


def test_a_failing_trigger_never_breaks_the_announcement() -> None:
    """A trigger that raises is logged; the event still went out."""
    sockets = _Sockets()

    def trigger(target_ids: list[str]) -> None:
        """Fail.

        Raises
        ------
        RuntimeError
            Always.
        """
        raise RuntimeError("boom")

    service = QualityMeasurementService(SimpleNamespace(), sockets, suggestion_trigger=trigger)

    service.announce_summaries([{"target_id": "M 81", "frames_measured": 1, "rows_written": 1}])

    assert [event[0] for event in sockets.events] == ["quality:measured"]


def test_a_finished_target_sync_asks_for_a_refresh_and_a_calibration_sync_does_not() -> None:
    """A target sync triggers a refresh for it; a Flat folder sync does not."""
    triggers: list[list[str]] = []
    remote = SimpleNamespace(download_frames=lambda target=None, kind=None, dry_run=False: {})
    service = SyncService(SimpleNamespace(remote=remote), suggestion_trigger=triggers.append)

    service._trigger_suggestions("M 81")
    service._trigger_suggestions("Flat")

    assert triggers == [["M 81"]]


def test_the_sync_thread_triggers_after_the_library_sync() -> None:
    """Starting a sync runs the library sync, then the trigger."""
    from backend.services.infrastructure import thread_management

    triggers: list[list[str]] = []
    remote = SimpleNamespace(download_frames=lambda target=None, kind=None, dry_run=False: {})
    service = SyncService(SimpleNamespace(remote=remote), suggestion_trigger=triggers.append)

    service.start_sync("M 42")
    thread_management._syncing["M 42"].join(timeout=5.0)

    assert triggers == [["M 42"]]


def test_the_telescope_methods_pass_limits_through_an_autospec() -> None:
    """The limits reach the library, and the read shows them."""
    from astrometricslib import Telescope
    from wayfindinglib.api.observatory.equipment import EquipmentControl

    equipment = create_autospec(EquipmentControl, instance=True)
    scope = Telescope(id="scope-1", name="Scope", focal_length_mm=400.0)
    active = SimpleNamespace(telescope=scope)
    configurations = SimpleNamespace(
        get_default=lambda: active, set_default=lambda _: pytest.fail("the equipment did not change")
    )
    service = EquipmentService(SimpleNamespace(equipment=equipment), configurations=configurations)

    assert service.set_active_telescope("scope-1", {"min_altitude_deg": 25.0}) is True
    equipment.get_settings.assert_called_once_with(active)
    equipment.update_settings.assert_called_once_with(
        equipment.get_settings.return_value, min_altitude_deg=25.0
    )
    equipment.get_settings.return_value.model_dump.return_value = {"min_altitude_deg": 25.0}
    assert service.get_active_telescope() == scope.model_copy(update={"min_altitude_deg": 25.0})
    for method in ("observatory:get_active_telescope", "observatory:set_active_telescope"):
        assert method in RPC_METHODS
        assert rpc_registry._handlers[method][0] == "equipment_service"


def _wait_for(condition: Callable[[], bool]) -> bool:
    """Wait a little for something a thread does.

    Returns
    -------
    met : `bool`
        Whether it happened.
    """
    for _ in range(500):
        if condition():
            return True
        time.sleep(0.01)
    return condition()


def test_each_new_night_is_refreshed_once_and_not_during_a_session() -> None:
    """At the start, then when the schedule's night changes."""
    planning = _Planning()
    worker = _worker(planning)
    # Before and after the local noon that starts a new night.
    now = [datetime(2026, 12, 25, 11, 0).timestamp()]
    going = [True]
    worker.watch_nights(lambda: going[0], clock=lambda: now[0], check_s=0.01)
    try:
        time.sleep(0.05)
        planning.suggest.assert_not_called()
        going[0] = False
        assert _wait_for(lambda: planning.suggest.call_count == 1)
        time.sleep(0.05)
        assert planning.suggest.call_count == 1
        now[0] = datetime(2026, 12, 25, 13, 0).timestamp()
        assert _wait_for(lambda: planning.suggest.call_count == 2)
    finally:
        worker.stop_watching()
    assert [_names(call) for call in planning.suggest.call_args_list] == [None, None]
