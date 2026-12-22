"""Purpose: Say whether the computer's clock can be trusted.

Description: The direction of the horizon depends on the time: an error of
one minute moves it by a quarter of a degree. The mount gate therefore asks
whether the computer's clock is synchronized with a time server. Linux keeps
this as one flag, whichever program does the synchronizing, and
``timedatectl`` reads it. The flag drops by itself some hours after the last
contact with a time server.
"""

import logging
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- a fixed system program
import threading
import time

__all__ = ["computer_clock_is_synchronized"]

logger = logging.getLogger(__name__)

_GOOD_ANSWER_SECONDS = 60.0
"""How long a "synchronized" answer is used before asking again."""

_BAD_ANSWER_SECONDS = 5.0
"""How long any other answer is used, so a repaired clock is seen soon."""

_lock = threading.Lock()
_answer: bool | None = None
_answered_at: float | None = None


def _ask_system() -> bool | None:
    """Ask the operating system for the clock's state.

    Returns
    -------
    synchronized : `bool` or `None`
        `None` when the system cannot say.
    """
    program = shutil.which("timedatectl")
    if program is None:
        return None
    try:
        reply = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            [program, "show", "--property=NTPSynchronized", "--value"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        logger.debug("timedatectl did not answer: %s", error)
        return None
    return {"yes": True, "no": False}.get(reply.stdout.strip())


def computer_clock_is_synchronized() -> bool | None:
    """Say whether the computer's clock is synchronized.

    Returns
    -------
    synchronized : `bool` or `None`
        `None` when it cannot be found out, which a caller must treat as
        "not synchronized".
    """
    global _answer, _answered_at
    with _lock:
        now = time.monotonic()
        keep = _GOOD_ANSWER_SECONDS if _answer else _BAD_ANSWER_SECONDS
        if _answered_at is None or now - _answered_at >= keep:
            _answer = _ask_system()
            _answered_at = now
        return _answer
