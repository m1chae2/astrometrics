"""Purpose: Decide who may stop or start Ekos's scheduler.

Description: Several things stop and start it: a change of tonight's plan
being put in (`change_files`), the end at dawn (`dawn_files`), and Stop, Next
target and a new Start in this app. Only one may act at a time. Each takes one
lock on the telescope computer first: a folder, which can be made only once.
The scripts there and the app use the same shell functions. A lock left by
something that died is broken after `STALE_MINUTES`.
"""

import shlex

__all__ = ["LOCK_NAME", "SHELL", "STALE_MINUTES", "free_command", "owner_command", "take_command"]

LOCK_NAME = "scheduler-lock"
"""The lock's folder, in the fixed folder of the dark files."""

STALE_MINUTES = 3
"""A lock older than this was left behind. Nothing holds it longer than the
minute that the end at dawn waits for a picture and the park after it."""

SHELL = f"""lock_take() {{
    [ -n "$(find "$1" -maxdepth 0 -mmin +{STALE_MINUTES} 2>/dev/null)" ] && rm -rf "$1"
    mkdir "$1" 2>/dev/null || return 1
    echo "$2" > "$1/owner"
}}
lock_wait() {{
    waited=0
    until lock_take "$1" "$2"; do
        [ "$waited" -ge "$3" ] && return 1
        sleep 1
        waited=$((waited + 1))
    done
}}
lock_free() {{
    [ "$(cat "$1/owner" 2>/dev/null)" = "$2" ] && rm -rf "$1"
    return 0
}}
"""
"""``lock_take FOLDER OWNER``, ``lock_wait FOLDER OWNER SECONDS`` and
``lock_free FOLDER OWNER``."""


def take_command(path: str, owner: str) -> str:
    """Write the command that takes the lock if nobody holds it.

    Returns
    -------
    command : `str`
        A shell script that prints ``taken`` when it got the lock.
    """
    lock = shlex.quote(path)
    return f'{SHELL}mkdir -p "$(dirname {lock})" && lock_take {lock} {shlex.quote(owner)} && echo taken\n'


def free_command(path: str, owner: str) -> str:
    """Write the command that gives the lock back, if `owner` holds it.

    Returns
    -------
    command : `str`
        A shell script.
    """
    return f"{SHELL}lock_free {shlex.quote(path)} {shlex.quote(owner)}\n"


def owner_command(path: str) -> str:
    """Write the command that says who holds the lock.

    Returns
    -------
    command : `str`
        A shell script that prints the owner, or nothing when the lock is free
        or left behind.
    """
    lock = shlex.quote(path)
    return (
        f'[ -z "$(find {lock} -maxdepth 0 -mmin +{STALE_MINUTES} 2>/dev/null)" ] '
        f"&& cat {lock}/owner 2>/dev/null\ntrue\n"
    )
