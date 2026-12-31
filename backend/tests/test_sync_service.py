"""Purpose: Unit tests for the backend's thin SyncService.

Description: Copying frames and logs is `observatory.remote` in the
wayfinding library. The backend runs a frame sync on a thread, so
``telescope:is_syncing`` can follow it, and turns the library's log sync
reply into the shape the app shows.
"""

import logging
import threading
from types import SimpleNamespace

import pytest

from astrometricslib import get_configuration
from astrometricslib.exceptions import NotFoundError
from astrometricslib.jobs import JobStore, registered_job
from backend.services.infrastructure import sync_service, thread_management
from backend.services.infrastructure.sync_service import SyncService
from backend.services.processing.job_words import AUTOMATIC_KEY


class _Remote:
    """A stand-in `observatory.remote` that records its calls."""

    def __init__(self) -> None:
        """Start with no calls; frame syncs wait until released."""
        self.synced: list[str] = []
        self.release = threading.Event()
        self.log_release = threading.Event()
        self.log_release.set()
        self.log_syncs = 0
        self.log_error: Exception | None = None
        self.samples = 42

    def download_frames(
        self, target: object = None, kind: str | None = None, dry_run: bool = False
    ) -> SimpleNamespace:
        """Record the target, wait to be released, then report 2 copied frames.

        Returns
        -------
        result : `types.SimpleNamespace`
            A successful sync that copied two frames, with no measurements.
        """
        self.synced.append(target.id if target is not None else kind)
        self.release.wait(timeout=5.0)
        return SimpleNamespace(success=True, transferred=2, measurements=None)

    def download_logs(self) -> SimpleNamespace:
        """Return a log sync reply.

        Returns
        -------
        result : `types.SimpleNamespace`
            Three new guide logs and 42 stored samples.
        """
        self.log_syncs += 1
        self.log_release.wait(timeout=5.0)
        if self.log_error is not None:
            raise self.log_error
        return SimpleNamespace(
            guide_logs=SimpleNamespace(supported=True, remote_files=5, to_download=3),
            ingested={"guide_samples_stored": self.samples, "nights": ["2026-11-05"]},
        )


def test_start_sync_runs_the_library_sync_on_a_thread() -> None:
    """The sync runs in the background and `is_syncing` follows it."""
    remote = _Remote()
    service = SyncService(observatory_api=SimpleNamespace(remote=remote))

    assert service.start_sync("M 42") == {"started": True, "target_id": "M 42"}
    assert service.is_syncing("M 42") is True
    assert "M 42" in service.get_all_active_syncs()

    remote.release.set()
    thread_management._syncing["M 42"].join(timeout=5.0)
    # A finished copy must not count as running: it would block a change of
    # the observatory source.
    assert "M 42" not in service.get_all_active_syncs()
    assert remote.synced == ["M 42"]
    assert service.is_syncing("M 42") is False


def test_the_log_sync_reply_keeps_the_apps_shape() -> None:
    """The library's reply becomes the counts the app shows."""
    service = SyncService(observatory_api=SimpleNamespace(remote=_Remote()))

    reply = service.sync_telescope_logs()

    assert reply["status"] == "success"
    assert reply["guide_logs_downloaded"] == 3
    assert reply["guiding_samples_ingested"] == 42
    assert reply["fits_solves_recorded"] == 0


def test_new_frames_are_announced_when_the_sync_ends() -> None:
    """The UI event goes out once, when the sync that copied frames ends."""
    events: list[tuple[str, dict]] = []
    socket_manager = SimpleNamespace(
        broadcast_ui_event_sync=lambda action, payload: events.append((action, payload))
    )
    remote = _Remote()
    service = SyncService(observatory_api=SimpleNamespace(remote=remote), socket_manager=socket_manager)

    service.start_sync("M 31")
    thread_management._syncing["M 31"].join(timeout=0.5)
    assert service.is_syncing("M 31") is True
    assert events == []

    remote.release.set()
    thread_management._syncing["M 31"].join(timeout=5.0)
    assert events == [
        ("library:frames_updated", {"target_id": "M 31", "frames_added": 2, "is_calibration": False})
    ]


def test_a_calibration_folder_sync_is_announced_as_calibration() -> None:
    """A calibration folder sync is marked, so the app reads all targets."""
    events: list[tuple[str, dict]] = []
    socket_manager = SimpleNamespace(
        broadcast_ui_event_sync=lambda action, payload: events.append((action, payload))
    )
    remote = _Remote()
    remote.release.set()
    service = SyncService(observatory_api=SimpleNamespace(remote=remote), socket_manager=socket_manager)

    service.start_sync("Dark")
    thread_management._syncing["Dark"].join(timeout=5.0)
    assert events == [
        ("library:frames_updated", {"target_id": "Dark", "frames_added": 2, "is_calibration": True})
    ]


def test_two_starts_for_one_target_run_one_sync() -> None:
    """Two callers starting one target at once get one sync and one refusal."""
    remote = _Remote()
    service = SyncService(observatory_api=SimpleNamespace(remote=remote))
    replies: list[dict] = []
    barrier = threading.Barrier(8)

    def start() -> None:
        """Wait for the others, then start the sync."""
        barrier.wait()
        replies.append(service.start_sync("M 99"))

    callers = [threading.Thread(target=start) for _ in range(8)]
    for caller in callers:
        caller.start()
    for caller in callers:
        caller.join(timeout=5.0)

    assert sum(1 for reply in replies if reply["started"]) == 1
    refused = [reply for reply in replies if not reply["started"]]
    assert len(refused) == 7
    assert refused[0] == {"started": False, "target_id": "M 99", "reason": "already running"}

    remote.release.set()
    thread_management._syncing["M 99"].join(timeout=5.0)
    assert remote.synced == ["M 99"]


def _wait_for_log_sync(service: SyncService) -> None:
    """Wait for the background log sync thread to end."""
    thread = service._log_sync_thread
    assert thread is not None
    thread.join(timeout=5.0)


def test_log_sync_is_single_flight_and_quiet_when_busy() -> None:
    """A second start while one runs does nothing and reports it."""
    remote = _Remote()
    remote.log_release.clear()
    service = SyncService(observatory_api=SimpleNamespace(remote=remote))
    finished: list[object] = []

    assert service.start_log_sync(on_finished=finished.append) == {"started": True}
    assert service.start_log_sync() == {"started": False, "reason": "already running"}

    remote.log_release.set()
    _wait_for_log_sync(service)
    assert remote.log_syncs == 1
    assert len(finished) == 1 and finished[0] is not None
    assert service.start_log_sync() == {"started": True}
    _wait_for_log_sync(service)


def test_failing_log_sync_warns_once_and_reports_none(caplog: pytest.LogCaptureFixture) -> None:
    """A failure is a warning, the listener gets None, and nothing raises."""
    remote = _Remote()
    remote.log_error = RuntimeError("network down")
    service = SyncService(observatory_api=SimpleNamespace(remote=remote))
    finished: list[object] = []

    service.start_log_sync(on_finished=finished.append)
    _wait_for_log_sync(service)

    assert finished == [None]
    assert [record.levelname for record in caplog.records] == ["WARNING"]


def test_new_guiding_samples_are_announced_with_their_nights() -> None:
    """The guiding event carries the nights; no samples, no event."""
    events: list[tuple[str, dict]] = []
    socket_manager = SimpleNamespace(
        broadcast_ui_event_sync=lambda action, payload: events.append((action, payload))
    )
    remote = _Remote()
    service = SyncService(observatory_api=SimpleNamespace(remote=remote), socket_manager=socket_manager)

    service.sync_telescope_logs()
    assert events == [("library:guiding_updated", {"night_ids": ["2026-11-05"], "samples_stored": 42})]

    remote.samples = 0
    service.sync_telescope_logs()
    assert len(events) == 1


def test_is_log_sync_running_follows_the_log_thread() -> None:
    """The log copy thread shows as running until it ends."""
    remote = _Remote()
    remote.log_release.clear()
    service = SyncService(observatory_api=SimpleNamespace(remote=remote))
    assert service.is_log_sync_running() is False

    service.start_log_sync()
    assert service.is_log_sync_running() is True

    remote.log_release.set()
    _wait_for_log_sync(service)
    assert service.is_log_sync_running() is False


def test_a_target_with_nothing_on_the_telescope_yet_is_no_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """It has no folder there until its first picture."""

    def download_frames(*_args: object, **_kwargs: object) -> None:
        """Find no folder.

        Raises
        ------
        NotFoundError
            Always.
        """
        raise NotFoundError("No remote target folder matches 'M 1'.")

    remote = SimpleNamespace(download_frames=download_frames)
    service = SyncService(observatory_api=SimpleNamespace(remote=remote))
    finished = threading.Event()

    service.start_sync("M 1", on_finished=lambda _id, _result: finished.set())

    assert finished.wait(5.0)
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]


def test_a_new_picture_is_announced_before_the_sync_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app hears of a copied picture while the sync still measures."""
    monkeypatch.setattr(sync_service, "PICTURE_LOOK_SECONDS", 0.01)
    remote, heard, pictures = _Remote(), threading.Event(), ["/old.fits"]
    events: list[str] = []

    def broadcast(action: str, payload: dict) -> None:
        """Keep the event's name."""
        events.append(action)
        heard.set()

    service = SyncService(
        SimpleNamespace(remote=remote),
        socket_manager=SimpleNamespace(broadcast_ui_event_sync=broadcast),
        newest_picture=lambda: pictures[-1],
    )
    service.start_sync("Dark")
    assert not heard.wait(0.1), "nothing new was copied yet"
    pictures.append("/new.fits")
    assert heard.wait(2.0)
    assert events == ["library:picture_arrived"]
    remote.release.set()


def test_an_automatic_copy_is_marked_and_a_users_copy_is_not() -> None:
    """The job of a copy the app started by itself says so."""

    class _RecordingRemote(_Remote):
        """A remote whose copy is recorded as a job, like the library's."""

        def download_frames(
            self, target: object = None, kind: str | None = None, dry_run: bool = False
        ) -> SimpleNamespace:
            """Record the copy as a ``remote_sync`` job.

            Returns
            -------
            result : `types.SimpleNamespace`
                The reply of the plain remote.
            """
            with registered_job(job_type="remote_sync", target_id=target.id):
                return super().download_frames(target, kind, dry_run)

    remote = _RecordingRemote()
    remote.release.set()
    service = SyncService(observatory_api=SimpleNamespace(remote=remote))

    service.start_automatic_sync("Copied by the app")
    thread_management._syncing["Copied by the app"].join(timeout=5.0)
    service.start_sync("Copied when asked")
    thread_management._syncing["Copied when asked"].join(timeout=5.0)

    store = JobStore(str(get_configuration().get_logs_db_path()))
    marks = {
        job.target_id: (job.output_metrics or {}).get(AUTOMATIC_KEY)
        for job in store.get_recent_jobs(limit=50)
        if job.target_id.startswith("Copied")
    }
    assert marks == {"Copied by the app": True, "Copied when asked": None}
