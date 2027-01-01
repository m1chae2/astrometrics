"""Purpose: Give the simulated telescope computer a wrong clock.

Description: On 29 December 2026 the telescope computer came back from a
restart 4 days and 1 hour behind, and the app only showed guiding as off,
because the guide readings looked old. This is the fault ``clock`` of
`simulator.trouble`. It changes what the app reads, and no clock of this
computer:

- **Commands over SSH.** A ``date`` program of the telescope computer's own
  gives the wrong time (`write_date_program`).
- **Guiding.** The app reaches PHD2 through a relay (this program), which
  moves the time in each of PHD2's messages (`shift_times`).

The times in pictures, in PHD2's guide log and of the mount stay right.

The relay runs as ``python -m simulator.clock_fault --listen N --target M
--seconds S``. It listens on 127.0.0.1 only and needs only the standard
library.
"""

import argparse
import re
import shlex
import shutil
import socket
import sys
import threading
from pathlib import Path

__all__ = ["CLOCK_BIN_VARIABLE", "main", "remove_date_program", "shift_times", "write_date_program"]

#: Names the folder of the telescope computer's own programs, for
#: ``telescope_login.sh``.
CLOCK_BIN_VARIABLE = "ASTROMETRICS_SIMULATOR_CLOCK_BIN"
#: The relay listens and connects on this computer only.
HOST = "127.0.0.1"
_TIMESTAMP = re.compile(rb'("Timestamp":)\s*(\d+(?:\.\d+)?)')


def write_date_program(folder: Path, seconds: float) -> Path:
    """Write a ``date`` that says a wrong time.

    Parameters
    ----------
    folder : `pathlib.Path`
        The folder for it. ``telescope_login.sh`` puts it first on the PATH
        of each command.
    seconds : `float`
        How far ahead of the right time it is; negative is behind.

    Returns
    -------
    folder : `pathlib.Path`
        The same folder.
    """
    real = shutil.which("date") or "/bin/date"
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / "date"
    program.write_text(
        "#!/bin/sh\n"
        "# Written by simulator/clock_fault.py: the telescope computer's clock is wrong.\n"
        f'exec {shlex.quote(real)} -d "{round(seconds)} seconds" "$@"\n',
        encoding="utf-8",
    )
    program.chmod(0o755)
    return folder


def remove_date_program(folder: Path) -> None:
    """Take away the wrong clock that an earlier session left.

    The folder is kept between sessions, and its ``date`` would go on giving
    the wrong time.

    Parameters
    ----------
    folder : `pathlib.Path`
        The folder of the telescope computer's own programs.
    """
    (folder / "date").unlink(missing_ok=True)


def shift_times(line: bytes, seconds: float) -> bytes:
    """Move the time in one of PHD2's messages.

    Parameters
    ----------
    line : `bytes`
        One message, a line of JSON.
    seconds : `float`
        How far to move it.

    Returns
    -------
    line : `bytes`
        The message with its ``Timestamp`` moved; anything else as it was.
    """
    return _TIMESTAMP.sub(lambda found: b"%s%.3f" % (found[1], float(found[2]) + seconds), line)


def _pipe(source: socket.socket, destination: socket.socket, seconds: float | None) -> None:
    """Pass on what arrives, moving the times when `seconds` is given."""
    waiting = b""
    try:
        while data := source.recv(65536):
            if seconds is None:
                destination.sendall(data)
                continue
            *lines, waiting = (waiting + data).split(b"\n")
            if lines:
                destination.sendall(b"".join(shift_times(line, seconds) + b"\n" for line in lines))
    except OSError:
        pass
    finally:
        for end in (source, destination):
            try:
                end.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _serve(listener: socket.socket, target: int, seconds: float) -> None:
    """Join each caller to PHD2 until the listener closes."""
    while True:
        try:
            caller, _ = listener.accept()
        except OSError:
            return
        try:
            phd2 = socket.create_connection((HOST, target), timeout=10)
        except OSError:
            caller.close()  # PHD2 is not up: a status, and the app tries again
            continue
        phd2.settimeout(None)
        threading.Thread(target=_pipe, args=(caller, phd2, None), daemon=True).start()
        threading.Thread(target=_pipe, args=(phd2, caller, seconds), daemon=True).start()


def main(arguments: list[str] | None = None) -> int:
    """Run the relay until it is stopped.

    Parameters
    ----------
    arguments : `list` [`str`], optional
        The command line. Default: ``sys.argv[1:]``.

    Returns
    -------
    status : `int`
        0.
    """
    parser = argparse.ArgumentParser(description="Relay PHD2 with a wrong clock.")
    parser.add_argument("--listen", type=int, required=True, help="the port to listen on")
    parser.add_argument("--target", type=int, required=True, help="PHD2's port")
    parser.add_argument("--seconds", type=float, required=True, help="how far the clock is ahead")
    options = parser.parse_args(arguments)
    with socket.create_server((HOST, options.listen)) as listener:
        _serve(listener, options.target, options.seconds)
    return 0


if __name__ == "__main__":
    sys.exit(main())
