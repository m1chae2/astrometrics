"""Purpose: End the child process that holds the library in a test.

Description: Shared by the tests of the library claim.
"""

import subprocess  # ruff: ignore[suspicious-subprocess-import] -- ends the tests' own child


def end_holder(holder: subprocess.Popen) -> None:
    """Let the child end by itself, and wait until its claim is given back.

    The child waits for the end of its input, which this closes. Killing it
    is not enough on Windows: a virtual environment's python.exe is a
    launcher, so the kill returns while the real interpreter, which holds the
    claim, is still ending. The launcher itself waits for that interpreter.

    Parameters
    ----------
    holder : `subprocess.Popen`
        The child, started with pipes for its input and output.
    """
    holder.communicate(timeout=30)
