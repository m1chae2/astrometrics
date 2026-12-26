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
from astrometricslib.foundation.config import AppConfiguration, get_configuration
from astrometricslib.foundation.jobs.runner import registered_job
from astrometricslib.foundation.jobs.store import JobStore
from astrometricslib.foundation.paths import scratch_directory
from astrometricslib.foundation.storage.local_database import connect_db, connect_db_for_read
from astrometricslib.foundation.storage.process_locks import claim_library, library_holder
from astrometricslib.jobs import run_as_background_job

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
    """A writing store raises before it creates its database.

    The app takes the library this way when it starts.
    """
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


WRITER_PROGRAM = (
    "from astrometricslib import Astrometrics, get_configuration\n"
    "from astrometricslib.jobs import JobStore\n"
    "astrometrics = Astrometrics(get_configuration())\n"
    "astrometrics.targets.create('Jupiter')\n"
    "astrometrics.targets.create('Saturn')\n"
    "JobStore(get_configuration().get_logs_db_path())\n"
)
"""Makes a library with data in it, then exits and so gives the claim back."""

READER_PROGRAM = (
    "import os\n"
    "import sys\n"
    "from astrometricslib import Astrometrics, get_configuration\n"
    "from astrometricslib.exceptions import LibraryInUseError\n"
    "from astrometricslib.foundation.storage import process_locks\n"
    "from wayfindinglib import Wayfinder\n"
    "configuration = get_configuration()\n"
    "astrometrics = Astrometrics(configuration)\n"
    "found = len(astrometrics.targets.query().items)\n"
    "astrometrics.stars.query()\n"
    "astrometrics.jobs.query()\n"
    "astrometrics.calibration.query()\n"
    "wayfinder = Wayfinder(configuration, astrometrics=astrometrics, simulated=True)\n"
    "wayfinder.planner.schedules.query()\n"
    "wayfinder.planner.observations.query()\n"
    "wayfinder.planner.catalogs.query()\n"
    "wayfinder.observatory.performance.query()\n"
    "print('read', found, len(process_locks._library_claims), flush=True)\n"
    "sys.stdin.readline()\n"
    "if len(sys.argv) > 1:\n"
    "    try:\n"
    "        astrometrics.targets.create('Altair')\n"
    "    except LibraryInUseError:\n"
    "        print('refused', flush=True)\n"
    "    else:\n"
    "        print('written', flush=True)\n"
)
"""Reads the library as a script does, and says how many claims it took."""


def _child_environment(config_in_tmp_path: AppConfiguration, tmp_path: Path) -> dict[str, str]:
    """Give a child process this test's settings file and cache folder.

    Returns
    -------
    environment : `dict` [`str`, `str`]
        The test's environment plus the path of its own settings file.
    """
    environment = os.environ.copy()
    environment["ASTROMETRICS_CONFIG_PATH"] = str(tmp_path / "astrometrics.config.toml")
    return environment


def _run_reader(environment: dict[str, str], *arguments: str) -> tuple[list[str], str]:
    """Run a fresh process that reads, then ends.

    Parameters
    ----------
    environment : `dict` [`str`, `str`]
        The child's environment.
    *arguments : `str`
        Extra command-line words for the reader program.

    Returns
    -------
    words : `list` [`str`]
        The words of the line the reader printed after its reads.
    after : `str`
        What the reader printed once it tried a write, or an empty string.
    """
    reader = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
        [sys.executable, "-c", READER_PROGRAM, *arguments],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
    )
    assert reader.stdout is not None
    assert reader.stdin is not None
    line = reader.stdout.readline()
    if not line:
        pytest.fail(f"The reading process failed: {reader.communicate(timeout=60)[1][-1500:]}")
    reader.stdin.write("\n")
    reader.stdin.flush()
    output, errors = reader.communicate(timeout=60)
    assert reader.returncode == 0, errors[-1500:]
    return line.split(), output.strip()


def _make_library_with_data(environment: dict[str, str]) -> None:
    """Make targets and a job database in a short-lived process.

    Parameters
    ----------
    environment : `dict` [`str`, `str`]
        The child's environment.
    """
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        [sys.executable, "-c", WRITER_PROGRAM], capture_output=True, text=True, env=environment, check=False
    )
    assert result.returncode == 0, result.stderr[-1500:]


def test_a_fresh_process_reads_without_taking_the_claim(
    config_in_tmp_path: AppConfiguration, tmp_path: Path
) -> None:
    """Building the library objects and reading take no claim."""
    environment = _child_environment(config_in_tmp_path, tmp_path)
    _make_library_with_data(environment)
    assert library_holder() is None

    words, _ = _run_reader(environment)

    assert words == ["read", "2", "0"]
    assert library_holder() is None


def test_a_fresh_process_reads_while_another_process_holds_the_claim(
    config_in_tmp_path: AppConfiguration, tmp_path: Path
) -> None:
    """Reads work and a write is refused while another program holds it."""
    environment = _child_environment(config_in_tmp_path, tmp_path)
    _make_library_with_data(environment)
    running = Holder()
    try:
        words, after = _run_reader(environment, "write")
        assert words == ["read", "2", "0"]
        assert after == "refused"
        found = library_holder()
        assert found is not None
        assert found["process_id"] == running.process_id
    finally:
        running.stop()


def _job_then_wait(body: str) -> str:
    """Write a program that runs one job, then stays open as a server does.

    Returns
    -------
    program : `str`
        The program. It says ``ready`` once the job is done.
    """
    return (
        "import os, sys\n"
        "from astrometricslib.jobs import run_as_background_job\n"
        "from astrometricslib.foundation.storage.process_locks import claim_library\n"
        f"{body}"
        "print('ready', os.getpid(), flush=True)\n"
        "sys.stdin.readline()\n"
    )


@pytest.mark.parametrize(
    "body",
    [
        "run_as_background_job(lambda: 1, job_type='diagnostics')\n",
        "run_as_background_job(lambda: 1, job_type='planning')\n",
        "run_as_background_job(claim_library, job_type='planning')\n",
        "run_as_background_job(lambda: 1, job_type='target')\n",
    ],
    ids=["lookup", "planning lookup", "a lookup that writes", "a writing job"],
)
def test_a_finished_job_holds_no_claim(body: str) -> None:
    """A server does not keep the library after a job."""
    server = Holder(_job_then_wait(body))
    try:
        assert library_holder() is None
        claim_library()
    finally:
        server.stop()


def test_a_lookup_is_not_refused_while_another_program_holds(holder: Holder) -> None:
    """A lookup needs no claim, so the app holding it does not stop it."""
    assert run_as_background_job(lambda: 1, job_type="diagnostics")["result"] == 1


def test_a_claim_held_before_a_job_stays_held() -> None:
    """The app keeps the claim it took for itself."""
    body = "claim_library()\nrun_as_background_job(lambda: 1, job_type='target')\n"
    app = Holder(_job_then_wait(body))
    try:
        assert library_holder() is not None
    finally:
        app.stop()
