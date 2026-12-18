"""Tests for the library claim: one process at a time may write the library.

Each test starts a real second process that holds the claim, because the claim
is an operating system file lock that only means something between processes.
The lock files live in the per-test cache folder (see the root `conftest.py`),
which child processes inherit through the environment.
"""

import os
import sqlite3
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- a real second process is the point
import sys
from collections.abc import Generator
from pathlib import Path

import pytest

from astrometricslib.exceptions import LibraryInUseError
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.jobs.runner import registered_job
from astrometricslib.foundation.jobs.store import JobStore
from astrometricslib.foundation.paths import scratch_directory
from astrometricslib.foundation.storage.local_database import connect_db, connect_db_for_read
from astrometricslib.foundation.storage.process_locks import claim_library, library_holder

HOLDER_PROGRAM = (
    "import os\n"
    "import sys\n"
    "from astrometricslib.foundation.storage.process_locks import claim_library\n"
    "claim_library()\n"
    "print('ready', os.getpid(), flush=True)\n"
    "sys.stdin.readline()\n"
)


class Holder:
    """A second process that holds the library claim until told to stop."""

    def __init__(self, program: str = HOLDER_PROGRAM) -> None:
        """Start the process and wait until it says it holds the claim."""
        self.process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
            [sys.executable, "-c", program],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=os.environ.copy(),
        )
        assert self.process.stdout is not None
        word, process_id = self.process.stdout.readline().split()
        assert word == "ready"
        # On Windows a virtual environment's python.exe is a launcher that runs
        # the real interpreter as its child, so the started process's id is not
        # the id of the process that holds the claim. The holder says its own.
        self.process_id = int(process_id)

    def stop(self) -> None:
        """End the process, which frees the claim."""
        if self.process.poll() is None and self.process.stdin is not None:
            self.process.stdin.write("\n")
            self.process.stdin.flush()
        self.process.wait(timeout=30)


@pytest.fixture
def holder() -> Generator[Holder]:
    """Run a process that holds the claim, and stop it after the test.

    Yields
    ------
    holder : `Holder`
        The running holder.
    """
    running = Holder()
    try:
        yield running
    finally:
        running.stop()


def test_nobody_holds_the_claim_so_writes_work(tmp_path: Path) -> None:
    """With no other holder, a write claims the library and works as before."""
    assert library_holder() is None
    connection = connect_db(str(tmp_path / "library.db"))
    connection.execute("CREATE TABLE t (x INTEGER)")
    connection.commit()
    connection.close()
    assert library_holder() is None


def test_second_process_is_refused_and_names_the_holder(holder: Holder, tmp_path: Path) -> None:
    """A write while another process holds the claim touches nothing."""
    database = tmp_path / "library.db"
    found = library_holder()
    assert found is not None
    assert found["process_id"] == holder.process_id
    with pytest.raises(LibraryInUseError, match=f"process {holder.process_id}"):
        claim_library()
    with pytest.raises(LibraryInUseError):
        connect_db(str(database))
    assert not database.exists()


def test_reading_opens_read_only_while_another_process_holds(holder: Holder, tmp_path: Path) -> None:
    """Reads still work, on a connection that cannot change the file."""
    database = tmp_path / "library.db"
    plain = sqlite3.connect(database)
    plain.execute("CREATE TABLE t (x INTEGER)")
    plain.execute("INSERT INTO t VALUES (1)")
    plain.commit()
    plain.close()
    connection = connect_db_for_read(str(database))
    try:
        assert connection.execute("SELECT x FROM t").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            connection.execute("INSERT INTO t VALUES (2)")
    finally:
        connection.close()
    assert holder.process.poll() is None


def test_claim_is_released_when_the_holder_exits(holder: Holder, tmp_path: Path) -> None:
    """After the holder exits, this process can claim and write."""
    with pytest.raises(LibraryInUseError):
        claim_library()
    holder.stop()
    assert library_holder() is None
    connect_db(str(tmp_path / "library.db")).close()


def test_files_in_the_cache_folder_take_no_claim(holder: Holder) -> None:
    """Rebuildable caches stay writable by every program."""
    cache_database = Path(scratch_directory()) / "catalogs" / "cache.db"
    connect_db(str(cache_database)).close()
    assert cache_database.exists()


def test_job_store_is_refused_before_anything_is_created(holder: Holder, tmp_path: Path) -> None:
    """A writing store raises before it creates its database."""
    database = tmp_path / "logs.db"
    with pytest.raises(LibraryInUseError):
        JobStore(str(database))
    assert not database.exists()


def test_refused_job_writes_no_file(holder: Holder) -> None:
    """A job refused for the claim creates no log file and no logs database."""
    configuration = get_configuration()
    logs_path = Path(configuration.get_logs_path())
    logs_database = Path(configuration.get_logs_db_path())
    before = sorted(logs_path.rglob("*")) if logs_path.exists() else []
    database_existed = logs_database.exists()
    ran = False
    with pytest.raises(LibraryInUseError), registered_job(job_type="analysis", target_id="M 13"):
        ran = True
    assert not ran
    after = sorted(logs_path.rglob("*")) if logs_path.exists() else []
    assert after == before
    assert logs_database.exists() == database_existed


def test_child_of_the_holder_may_write() -> None:
    """A worker process started by the holder shares the holder's claim."""
    program = (
        "import subprocess, sys\n"
        "from astrometricslib.foundation.storage.process_locks import claim_library\n"
        "claim_library()\n"
        "child = 'from astrometricslib.foundation.storage.process_locks import claim_library;"
        ' claim_library(); print("child ok")\'\n'
        "result = subprocess.run([sys.executable, '-c', child], capture_output=True, text=True)\n"
        "print(result.stdout.strip() or result.stderr.strip()[-200:])\n"
    )
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        [sys.executable, "-c", program], capture_output=True, text=True, env=os.environ.copy(), check=False
    )
    assert "child ok" in result.stdout, result.stderr
