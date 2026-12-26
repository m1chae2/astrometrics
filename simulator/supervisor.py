"""Purpose: Run one simulator process so it can never outlive its owner.

Description: The app (or the TPM harness) starts every stand-in through this
supervisor. The supervisor starts the real command in its own process group
and then watches its parent. If the parent process ends for any reason,
including a crash or ``kill -9``, or the supervisor gets SIGTERM, it ends the
whole group. That leaves no orphan INDI server or simulator behind.

Some programs start helpers in a group of their own: an SSH server does for
every session. On Linux the supervisor therefore adopts what its command
leaves behind (it is their "subreaper") and ends that too.

Usage::

    python -m simulator.supervisor -- command [arguments]
"""

import ctypes
import os
import signal
import subprocess
import sys
import time

#: Seconds between looks at the parent.
POLL_SECONDS = 0.5
#: Seconds a group gets to end after SIGTERM before it is killed.
GRACE_SECONDS = 3.0
#: Linux's number for the request to adopt orphaned descendants (``prctl``).
SET_CHILD_SUBREAPER = 36


def _adopt_orphans() -> None:
    """Become the parent of descendants whose own parent ends (Linux only)."""
    try:
        ctypes.CDLL(None).prctl(SET_CHILD_SUBREAPER, 1, 0, 0, 0)
    except AttributeError, OSError:
        pass


def _children() -> list[int]:
    """List the processes whose parent is this supervisor.

    Returns
    -------
    children : `list` [`int`]
        Their process ids. Ended ones are collected first.
    """
    try:
        while os.waitpid(-1, os.WNOHANG)[0]:
            pass
    except ChildProcessError:
        return []
    found = []
    for entry in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", encoding="utf-8", errors="replace") as stat:
                # The command name sits in parentheses and may hold spaces.
                fields = stat.read().rsplit(")", 1)[1].split()
        except OSError, IndexError:
            continue
        if int(fields[1]) == os.getpid():
            found.append(int(entry))
    return found


def _end_leftovers() -> None:
    """End what the command left behind outside its group."""
    deadline = time.time() + GRACE_SECONDS
    while children := _children():
        for pid in children:
            try:
                os.kill(pid, signal.SIGTERM if time.time() < deadline else signal.SIGKILL)
            except ProcessLookupError, PermissionError:
                pass
        if time.time() > deadline + GRACE_SECONDS:
            return
        time.sleep(0.1)


def _end_group(child: subprocess.Popen) -> None:
    """End the child's process group, politely first.

    Parameters
    ----------
    child : `subprocess.Popen`
        The supervised process, started with its own session.
    """
    try:
        os.killpg(child.pid, signal.SIGTERM)
    except ProcessLookupError, PermissionError:
        return
    deadline = time.time() + GRACE_SECONDS
    while time.time() < deadline and child.poll() is None:
        time.sleep(0.1)
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError, PermissionError:
        pass


def supervise(command: list[str]) -> int:
    """Run `command` until it ends or the parent goes away.

    The parent is whichever process started this supervisor.

    Parameters
    ----------
    command : `list` [`str`]
        The command and its arguments.

    Returns
    -------
    status : `int`
        The command's exit status, or 143 when this supervisor was stopped.
    """
    parent_pid = os.getppid()
    _adopt_orphans()
    child = subprocess.Popen(command, start_new_session=True)
    stopping = []

    def stop(_signal_number: int, _frame: object) -> None:
        """Remember that a stop was asked for."""
        stopping.append(True)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while True:
        if stopping or os.getppid() != parent_pid:
            _end_group(child)
            _end_leftovers()
            return 143
        try:
            # Returns as soon as the command ends.
            status = child.wait(timeout=POLL_SECONDS)
            _end_leftovers()
            return status
        except subprocess.TimeoutExpired:
            continue


def main() -> int:
    """Read the command line and supervise.

    Returns
    -------
    status : `int`
        See `supervise`.
    """
    arguments = sys.argv[1:]
    if len(arguments) < 2 or arguments[0] != "--":
        sys.stderr.write("usage: supervisor -- command [arguments]\n")
        return 2
    return supervise(arguments[1:])


if __name__ == "__main__":
    sys.exit(main())
