"""Tests for the one-command-at-a-time handshake over Siril's pipes.

Siril's pipe protocol executes a single command at a time. Writing the
next command while the current one is still running aborts it, so
`send_commands` must wait for each command's own "status:" line --
published to a queue by `read_output` reading the other pipe -- before
writing the next. These tests pin that handshake without needing Siril:
they drive `send_commands` against a real FIFO and feed the queue by
hand.

They also cover `_open_pipe_or_die`, the helper that bounds the wait for
Siril to open its end of a FIFO in the first place: a plain `open()` on a
FIFO blocks until a peer connects, and if Siril dies before ever reaching
that point (a crash inside a sandbox, a version too old to understand
`-p/-r/-w`), nothing will ever connect and that open() hangs forever with
no way for the caller to notice.
"""

import contextvars
import logging
import os
import pathlib
import queue
import subprocess
import threading
import time
import types

import pytest

from astrometricslib._internal.drivers.siril import stacking as siril_stacking
from astrometricslib._internal.drivers.siril.core import session
from astrometricslib.foundation.errors import ExternalServiceError

pytestmark = pytest.mark.linux_only("the pipes are FIFO files made with os.mkfifo")


@pytest.fixture
def processor(monkeypatch: pytest.MonkeyPatch) -> siril_stacking.ImageProcessing:
    """Build an `ImageProcessing` without touching config or the library.

    Returns
    -------
    processor : `ImageProcessing`
        An instance with `__init__` stubbed out, usable for the pipe
        methods alone.
    """
    monkeypatch.setattr(siril_stacking.ImageProcessing, "__init__", lambda self: None, raising=False)
    instance = siril_stacking.ImageProcessing()
    instance.last_run_diagnostics = {}
    return instance


def _read_lines(path: str, count: int, out: list[str]) -> None:
    """Read `count` newline-terminated commands from the FIFO into `out`."""
    with open(path) as pipe:
        for line in pipe:
            out.append(line.strip())
            if len(out) >= count:
                return


def test_send_commands_waits_for_each_status_line(
    tmp_path: pathlib.Path, processor: siril_stacking.ImageProcessing
) -> None:
    """The second command is not written until the first reports status."""
    command_pipe = str(tmp_path / "siril_command.in")
    os.mkfifo(command_pipe)
    status_queue: queue.Queue[str] = queue.Queue()
    received: list[str] = []

    reader = threading.Thread(target=_read_lines, args=(command_pipe, 3, received), daemon=True)
    reader.start()

    writer = threading.Thread(
        target=processor.send_commands,
        args=(command_pipe, ["convert light", "stack r_light"]),
        kwargs={"status_queue": status_queue},
        daemon=True,
    )
    writer.start()

    # Nothing has been published to the queue, so the writer must be
    # parked after the first command. If it raced ahead, "stack" would
    # already be in `received`.
    reader.join(timeout=2)
    assert received == ["convert light"], received

    status_queue.put("status: success convert\n")
    status_queue.put("status: success stack\n")

    reader.join(timeout=5)
    writer.join(timeout=5)
    assert received == ["convert light", "stack r_light", "exit"]


def test_send_commands_stops_after_an_error_status(
    tmp_path: pathlib.Path, processor: siril_stacking.ImageProcessing
) -> None:
    """A failed command aborts the script instead of sending the rest."""
    command_pipe = str(tmp_path / "siril_command.in")
    os.mkfifo(command_pipe)
    status_queue: queue.Queue[str] = queue.Queue()
    status_queue.put("status: error command interrupted\n")
    received: list[str] = []

    reader = threading.Thread(target=_read_lines, args=(command_pipe, 2, received), daemon=True)
    reader.start()

    processor.send_commands(command_pipe, ["convert light", "stack r_light"], status_queue=status_queue)
    reader.join(timeout=5)

    # "stack" is never written; "exit" still is, so Siril shuts down.
    assert received == ["convert light", "exit"]


def test_send_commands_gives_up_when_no_status_arrives(
    tmp_path: pathlib.Path,
    processor: siril_stacking.ImageProcessing,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A silent Siril bounds the wait rather than hanging forever."""
    monkeypatch.setattr(session, "SIRIL_COMMAND_TIMEOUT_SECONDS", 0.1)
    command_pipe = str(tmp_path / "siril_command.in")
    os.mkfifo(command_pipe)
    received: list[str] = []

    reader = threading.Thread(target=_read_lines, args=(command_pipe, 2, received), daemon=True)
    reader.start()

    processor.send_commands(command_pipe, ["convert light", "stack r_light"], status_queue=queue.Queue())
    reader.join(timeout=5)

    assert received == ["convert light", "exit"]


def test_read_output_publishes_status_lines_to_the_queue(
    tmp_path: pathlib.Path, processor: siril_stacking.ImageProcessing
) -> None:
    """Every status line reaches the queue, so the writer can advance."""
    output_pipe = str(tmp_path / "siril_command.out")
    os.mkfifo(output_pipe)
    target_folder = tmp_path / "work"
    (target_folder / "process").mkdir(parents=True)
    status_queue: queue.Queue[str] = queue.Queue()

    def write_output() -> None:
        with open(output_pipe, "w") as pipe:
            pipe.write("log: converting\n")
            pipe.write("status: success convert\n")
            pipe.write("status: error stack\n")
            pipe.flush()

    writer = threading.Thread(target=write_output, daemon=True)
    writer.start()

    result = processor.read_output(output_pipe, str(target_folder), "M 13", status_queue=status_queue)
    writer.join(timeout=5)

    # An error status ends the read with no stacked file.
    assert result is None
    # The non-status "log:" line is not published; the two status lines are.
    assert status_queue.get_nowait().strip() == "status: success convert"
    assert status_queue.get_nowait().strip() == "status: error stack"
    assert status_queue.empty()


def test_a_single_saved_light_is_the_stack(
    tmp_path: pathlib.Path, processor: siril_stacking.ImageProcessing
) -> None:
    """A script for one light ends with a save, not a stack command."""
    output_pipe = str(tmp_path / "siril_command.out")
    os.mkfifo(output_pipe)
    work = tmp_path / "work" / "process"
    work.mkdir(parents=True)

    def write_output() -> None:
        """Save a master dark, then the light."""
        with open(output_pipe, "w") as pipe:
            pipe.write("status: success save\n")
            pipe.flush()
            # Siril needs seconds from the dark to the light. Here the file
            # appears whole, so the first line cannot find it half written.
            (work / "being_written.fits").write_bytes(b"stack")
            (work / "being_written.fits").rename(work / "result_stacked.fits")
            pipe.write("status: success save\n")

    writer = threading.Thread(target=write_output, daemon=True)
    writer.start()
    processor.gui_launched = True
    result = processor.read_output(output_pipe, str(work.parent), "M 13", output_file="one.fits")
    writer.join(timeout=5)

    assert result == str(work.parent / "one.fits")
    assert pathlib.Path(result).read_bytes() == b"stack"


def test_open_pipe_or_die_returns_once_a_peer_connects(tmp_path: pathlib.Path) -> None:
    """The common case: a peer opens the pipe before the deadline."""
    pipe_path = str(tmp_path / "command.in")
    os.mkfifo(pipe_path)
    process = subprocess.Popen(["sleep", "5"])
    try:
        reader = threading.Thread(target=lambda: open(pipe_path).close(), daemon=True)
        reader.start()

        pipe = session._open_pipe_or_die(pipe_path, "w", process, timeout=5)
        pipe.close()
        reader.join(timeout=5)
    finally:
        process.kill()
        process.wait()


def test_open_pipe_or_die_raises_once_the_process_exits(tmp_path: pathlib.Path) -> None:
    """A dead Siril is reported, instead of waited on forever."""
    pipe_path = str(tmp_path / "command.in")
    os.mkfifo(pipe_path)
    # Nothing ever opens the other end of this FIFO.
    process = subprocess.Popen(["true"])
    process.wait()

    started_at = time.monotonic()
    with pytest.raises(ExternalServiceError, match="exited"):
        session._open_pipe_or_die(pipe_path, "w", process, timeout=30)
    elapsed = time.monotonic() - started_at

    # The failure must be reported promptly off the dead process, not
    # only once the full 30s timeout budget elapses.
    assert elapsed < 5


def test_open_pipe_or_die_times_out_on_a_process_that_never_connects(tmp_path: pathlib.Path) -> None:
    """A stuck-but-alive Siril is bounded by the timeout, not waited on."""
    pipe_path = str(tmp_path / "command.in")
    os.mkfifo(pipe_path)
    process = subprocess.Popen(["sleep", "30"])
    try:
        with pytest.raises(ExternalServiceError):
            session._open_pipe_or_die(pipe_path, "w", process, timeout=0.3)
    finally:
        process.kill()
        process.wait()


def test_send_commands_uses_the_bounded_open_when_given_a_process(
    tmp_path: pathlib.Path, processor: siril_stacking.ImageProcessing
) -> None:
    """A dead Siril fails send_commands promptly, not by hanging it."""
    command_pipe = str(tmp_path / "siril_command.in")
    os.mkfifo(command_pipe)
    process = subprocess.Popen(["true"])
    process.wait()

    started_at = time.monotonic()
    # send_commands swallows the failure and logs it rather than raising,
    # matching its existing "Pipe write error" behavior -- the point here
    # is that it returns promptly instead of hanging in open().
    processor.send_commands(command_pipe, ["convert light"], process=process)
    elapsed = time.monotonic() - started_at

    assert elapsed < 5


def test_first_command_waits_for_siril_to_be_ready(
    tmp_path: pathlib.Path, processor: siril_stacking.ImageProcessing
) -> None:
    """A "ready" line that arrives late holds back the first command."""
    command_pipe = str(tmp_path / "siril_command.in")
    os.mkfifo(command_pipe)
    status_queue = session.SirilStatusQueue()
    received: list[str] = []
    reader = threading.Thread(target=_read_lines, args=(command_pipe, 2, received), daemon=True)
    reader.start()
    writer = threading.Thread(
        target=processor.send_commands,
        args=(command_pipe, ["setext fits"]),
        kwargs={"status_queue": status_queue},
        daemon=True,
    )
    writer.start()

    reader.join(timeout=0.5)
    assert received == []

    status_queue.ready.set()
    status_queue.put("status: success setext\n")
    reader.join(timeout=5)
    writer.join(timeout=5)
    assert received == ["setext fits", "exit"]


def test_a_siril_that_is_never_ready_gives_a_clear_error(
    tmp_path: pathlib.Path,
    processor: siril_stacking.ImageProcessing,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no "ready" line, no command is sent and the error is recorded."""
    monkeypatch.setattr(session, "SIRIL_PIPE_CONNECT_TIMEOUT_SECONDS", 0.2)
    command_pipe = str(tmp_path / "siril_command.in")
    os.mkfifo(command_pipe)
    received: list[str] = []
    reader = threading.Thread(target=_read_lines, args=(command_pipe, 1, received), daemon=True)
    reader.start()

    processor.send_commands(command_pipe, ["setext fits"], status_queue=session.SirilStatusQueue())
    reader.join(timeout=5)

    assert received == ["exit"]
    assert "ready" in processor.last_run_diagnostics[session.SIRIL_COMMUNICATION_ERROR_KEY]


def test_read_output_sets_the_ready_flag(
    tmp_path: pathlib.Path, processor: siril_stacking.ImageProcessing
) -> None:
    """The "ready" line from Siril sets the queue's ready flag."""
    output_pipe = str(tmp_path / "siril_command.out")
    os.mkfifo(output_pipe)
    status_queue = session.SirilStatusQueue()

    def write_output() -> None:
        with open(output_pipe, "w") as pipe:
            pipe.write("ready\nstatus: error stack\n")

    threading.Thread(target=write_output, daemon=True).start()
    processor.read_output(output_pipe, str(tmp_path), "M 13", status_queue=status_queue)

    assert status_queue.ready.is_set()


def test_a_lost_status_on_a_setup_command_is_resent_once(
    tmp_path: pathlib.Path,
    processor: siril_stacking.ImageProcessing,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A setup command with no status is sent again, then the run goes on."""
    monkeypatch.setattr(session, "SIRIL_QUICK_COMMAND_TIMEOUT_SECONDS", 0.5)
    command_pipe = str(tmp_path / "siril_command.in")
    os.mkfifo(command_pipe)
    status_queue = session.SirilStatusQueue()
    status_queue.ready.set()
    received: list[str] = []
    reader = threading.Thread(target=_read_lines, args=(command_pipe, 4, received), daemon=True)
    reader.start()
    writer = threading.Thread(
        target=processor.send_commands,
        args=(command_pipe, ["setext fits", "stack seq"]),
        kwargs={"status_queue": status_queue},
        daemon=True,
    )
    writer.start()

    # The first status is lost; the resend arrives after the short wait.
    reader.join(timeout=0.6)
    status_queue.put("status: success setext\n")
    status_queue.put("status: success stack\n")
    reader.join(timeout=5)
    writer.join(timeout=5)

    assert received == ["setext fits", "setext fits", "stack seq", "exit"]
    assert session.SIRIL_COMMUNICATION_ERROR_KEY not in processor.last_run_diagnostics


def test_a_silent_long_command_is_not_resent_and_is_recorded(
    tmp_path: pathlib.Path,
    processor: siril_stacking.ImageProcessing,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A long command with no answer is sent once and then reported."""
    monkeypatch.setattr(session, "SIRIL_COMMAND_TIMEOUT_SECONDS", 0.1)
    command_pipe = str(tmp_path / "siril_command.in")
    os.mkfifo(command_pipe)
    status_queue = session.SirilStatusQueue()
    status_queue.ready.set()
    received: list[str] = []
    reader = threading.Thread(target=_read_lines, args=(command_pipe, 2, received), daemon=True)
    reader.start()

    processor.send_commands(command_pipe, ["stack seq"], status_queue=status_queue)
    reader.join(timeout=5)

    assert received == ["stack seq", "exit"]
    message = processor.last_run_diagnostics[session.SIRIL_COMMUNICATION_ERROR_KEY]
    assert "did not answer the command 'stack seq'" in message


def test_a_writer_thread_error_reaches_only_the_running_jobs_log(
    tmp_path: pathlib.Path,
    processor: siril_stacking.ImageProcessing,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A line logged by the command writer thread stays in its own job's log.

    Two jobs log at once. The writer thread must carry the log context of
    the job that started it; a thread without it is copied into every job's
    log, which put one target's Siril errors into other targets' logs.
    """
    from astrometricslib._internal.drivers.siril.stacking import imaging_stacker
    from astrometricslib.foundation.jobs.runner import capture_job_logs

    stacker_logger = logging.getLogger(imaging_stacker.__name__)
    writer_done = threading.Event()

    def fake_send_commands(*_args: object, **_kwargs: object) -> None:
        """Log a Siril error from the writer thread, like a failed command."""
        stacker_logger.error("status: error seqapplyreg")
        writer_done.set()

    def fake_read_output(*_args: object, **_kwargs: object) -> None:
        """Wait for the writer, then report that nothing was stacked."""
        writer_done.wait(timeout=5)

    monkeypatch.setattr(processor, "send_commands", fake_send_commands, raising=False)
    monkeypatch.setattr(processor, "read_output", fake_read_output, raising=False)
    monkeypatch.setattr(processor, "_kill_process_tree", lambda *_args, **_kwargs: None, raising=False)

    run = types.SimpleNamespace(
        job_logger=stacker_logger,
        request=types.SimpleNamespace(id="request-a", output_file=None),
        library_dest=None,
        generate_rejmap=False,
    )
    staged = types.SimpleNamespace(
        command_pipe="unused", output_pipe="unused", status_queue=None, target_folder=str(tmp_path)
    )
    launch = types.SimpleNamespace(process=None)
    script = types.SimpleNamespace(
        commands=["seqapplyreg"], sequence_name="r_light", uses_phase_correlation=False
    )

    running_log = tmp_path / "running.log"
    other_log = tmp_path / "other.log"
    # The other job's capture is entered in a separate context, as it would
    # be on another job's own thread.
    other_context = contextvars.Context()
    other_capture = capture_job_logs(job_id="job-other", log_file_path=str(other_log))
    other_context.run(other_capture.__enter__)
    try:
        with capture_job_logs(job_id="job-running", log_file_path=str(running_log)):
            processor._stack(run, staged, launch, script)
    finally:
        other_context.run(other_capture.__exit__, None, None, None)

    assert "status: error seqapplyreg" in running_log.read_text()
    assert "status: error seqapplyreg" not in other_log.read_text()
