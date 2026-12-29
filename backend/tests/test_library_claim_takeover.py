"""Purpose: Tests that the backend becomes a full writer on a late claim.

Description: The backend starts read-only while another program holds the
library claim. When that program exits, `startup.check_library_claim` takes
the claim, and the services are not rebuilt (that would drop the app's
connections). These tests build the container read-only next to a real
holder process, end the holder, and check that a service built read-only
writes afterwards, its tables exist, the refusal of library writes stops,
and the app is told. The holder is a child process; the lock folder is moved
to a new temporary folder so the test process holds no claim there yet.
"""

import sqlite3
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- starts this test's own child
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import astrometricslib
from astrometricslib import AppConfiguration
from astrometricslib.exceptions import LibraryInUseError
from backend import startup
from backend.container import Container
from backend.routers import rpc_router
from backend.tests.library_holder import end_holder

HOLDER_PROGRAM = textwrap.dedent(
    """
    import os
    import sys
    from astrometricslib.jobs import JobStore
    JobStore(sys.argv[1])
    print("claimed", os.getpid(), flush=True)
    sys.stdin.read()
    """
)


@pytest.fixture
def read_only_container(
    config_in_tmp_path: AppConfiguration, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Container, subprocess.Popen]]:
    """Build a container while a child process holds the library claim.

    The child sets up the job database and keeps the claim until it
    ends. The job tables are then dropped, so the test can see the backend
    set them up again when it takes the claim. `startup` and the RPC router
    are pointed at this container.

    Yields
    ------
    container_and_holder : `tuple` [`Container`, `subprocess.Popen`]
        The read-only container and the running holder.
    """
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(astrometricslib, "get_configuration", lambda: config_in_tmp_path)
    logs_database = Path(config_in_tmp_path.get_logs_db_path())
    logs_database.parent.mkdir(parents=True, exist_ok=True)
    holder = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
        [sys.executable, "-c", HOLDER_PROGRAM, str(logs_database)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert holder.stdout is not None
    assert holder.stdout.readline().split()[0] == "claimed"
    with sqlite3.connect(logs_database) as connection:
        connection.execute("DROP TABLE processing_jobs")
    container = Container()
    monkeypatch.setattr(startup, "container", container)
    monkeypatch.setattr(rpc_router, "container", container)
    try:
        container.init_resources()
        yield container, holder
    finally:
        holder.kill()
        holder.wait()
        container.shutdown_resources()


def test_a_service_built_read_only_writes_after_the_claim_is_taken(
    read_only_container: tuple[Container, subprocess.Popen],
) -> None:
    """After takeover the job service writes with no rebuild."""
    container, holder = read_only_container
    assert container.library_claim.read_only
    assert container.library_claim.holder is not None
    with pytest.raises(LibraryInUseError):
        rpc_router._refuse_library_write_if_read_only("target:create")
    job_service = container.job_service
    job_repository = container.job_repository
    announcements: list[tuple[str, str]] = []
    container.astrometrics_service.broadcast_library_changed = lambda domain, reason: announcements.append((
        domain,
        reason,
    ))
    started_work = MagicMock()

    # The holder is still running: nothing changes.
    startup.check_library_claim(started_work)
    assert container.library_claim.read_only
    started_work.assert_not_called()
    assert container.astrometrics_service.get_state()["library"]["read_only"] is True

    end_holder(holder)
    startup.check_library_claim(started_work)

    started_work.assert_called_once_with()
    assert container.job_service is job_service
    assert container.job_repository is job_repository
    assert job_repository.read_only is False
    assert container.library_claim.read_only is False
    assert container.astrometrics_service.get_state()["library"]["read_only"] is False
    rpc_router._refuse_library_write_if_read_only("target:create")
    assert ("jobs", "library:claimed") in announcements

    job = job_service.create_job("TARGET", "stacking")
    assert job_service.get_job(job.id) is not None


def test_the_claim_is_not_lost_when_the_start_up_work_fails(
    read_only_container: tuple[Container, subprocess.Popen],
) -> None:
    """A failing `on_claimed` is logged and the chip still goes."""
    container, holder = read_only_container
    end_holder(holder)

    def fail() -> None:
        """Raise, as a broken start-up step would.

        Raises
        ------
        RuntimeError
            Always.
        """
        raise RuntimeError("boom")

    startup.check_library_claim(fail)

    assert container.astrometrics_service.get_state()["library"]["read_only"] is False
    assert container.job_repository.read_only is False
    assert container.job_service.create_job("TARGET", "stacking").id
