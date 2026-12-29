"""Purpose: Tests for the backend's claim on the library at start-up.

Description: The backend claims the library before anything else. When
another program holds the claim, it builds its services read-only and says
who holds it, and it takes the claim once the holder exits. A second program
is a real child process, and the lock folder is moved to a new temporary
folder so the test process holds no claim there yet.
"""

import subprocess  # ruff: ignore[suspicious-subprocess-import] -- starts this test's own child
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest

from astrometricslib import get_configuration
from astrometricslib.exceptions import LibraryInUseError
from backend.container import Container
from backend.services.infrastructure.library_claim import LibraryClaim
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
def other_program_holding_the_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[subprocess.Popen]:
    """Start a child process that claims the library in a fresh lock folder.

    On Windows a virtual environment's python.exe is a launcher that runs the
    real interpreter as its child, so `Popen.pid` is not the id of the process
    that holds the claim. The child prints its own id, kept on the returned
    object as ``holder_process_id``.

    Yields
    ------
    holder : `subprocess.Popen`
        The running child; when it ends, the claim is given back.
    """
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    holder = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
        [sys.executable, "-c", HOLDER_PROGRAM, str(tmp_path / "holder_logs.db")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert holder.stdout is not None
    word, process_id = holder.stdout.readline().split()
    assert word == "claimed"
    holder.holder_process_id = int(process_id)  # type: ignore[attr-defined]
    try:
        yield holder
    finally:
        holder.kill()
        holder.wait()


def test_the_claim_names_the_holder_and_is_taken_once_it_exits(
    tmp_path: Path, other_program_holding_the_library: subprocess.Popen
) -> None:
    """A held library gives a read-only claim; once free, it is taken."""
    claim = LibraryClaim(str(tmp_path / "logs.db"))

    assert claim.try_claim() is False
    assert claim.read_only
    assert claim.holder is not None
    assert claim.holder.process_id == other_program_holding_the_library.holder_process_id
    assert claim.status()["holder_process_id"] == other_program_holding_the_library.holder_process_id
    refusal = claim.refusal()
    assert isinstance(refusal, LibraryInUseError)
    assert str(other_program_holding_the_library.holder_process_id) in str(refusal)

    end_holder(other_program_holding_the_library)
    assert claim.try_claim() is True
    assert claim.read_only is False
    assert claim.refusal() is None
    assert claim.status() == {"read_only": False, "holder_process_id": None, "holder_command": ""}


def test_the_container_builds_read_only_while_another_program_holds_the_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, other_program_holding_the_library: subprocess.Popen
) -> None:
    """Start-up does not crash and reports the holder."""
    # A job database this process has not set up yet, the one the holder made.
    monkeypatch.setattr(get_configuration(), "get_logs_db_path", lambda: str(tmp_path / "holder_logs.db"))
    container = Container()
    try:
        container.init_resources()
        assert container.initialized
        assert container.library_claim.read_only
        assert (
            container.library_claim.holder.process_id == other_program_holding_the_library.holder_process_id
        )
    finally:
        container.shutdown_resources()


def test_the_library_is_claimed_before_the_observatory_control_is_built() -> None:
    """The claim comes first, so the INDI child process shares it.

    The Wayfinder starts the INDI process on the first call that needs it,
    after it is built, so a claim made before the Wayfinder exists is held
    before any child can start.
    """
    import wayfindinglib

    order: list[str] = []
    real_try_claim = LibraryClaim.try_claim
    real_wayfinder = wayfindinglib.Wayfinder

    def recording_try_claim(self: LibraryClaim) -> bool:
        """Note the claim, then do it.

        Returns
        -------
        is_writer : `bool`
            What the real method gave.
        """
        order.append("claim")
        return real_try_claim(self)

    def recording_wayfinder(*args: object, **kwargs: object) -> object:
        """Note the build, then do it.

        Returns
        -------
        wayfinder : `object`
            The real Wayfinder.
        """
        order.append("wayfinder")
        return real_wayfinder(*args, **kwargs)

    container = Container()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(LibraryClaim, "try_claim", recording_try_claim)
        patch.setattr(wayfindinglib, "Wayfinder", recording_wayfinder)
        try:
            container.init_resources()
        finally:
            container.shutdown_resources()

    assert order[:2] == ["claim", "wayfinder"]
