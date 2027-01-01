"""Purpose: Put a change of tonight's plan into a night that Ekos is taking.

Description: Ekos cannot change its list while it runs: loading a schedule
removes every job first, the running one too (KStars 3.8.3,
``schedulerprocess.cpp``, ``loadScheduler``), and it has no call that appends.
But it waits for a job's script after the last picture of its last row,
before it goes on (``capture/cameraprocess.cpp``, ``processJobCompletion1``).

So every job sent gets that script (`write_between_script`). It does nothing
unless a change waits and the script that puts it in (`write_apply_script`) is
alive. Then it waits, at most `HOLD_S`. Meanwhile the other script stops the
schedule, with no picture being taken and no slew under way, lets the job's
script end, and loads and starts the new list. It runs on the telescope
computer by itself, so the change also goes in with the app closed. A list
that Ekos does not take is replaced with the old one; if that fails too, the
night is ended and the mount parked.
"""

import shlex
from pathlib import PurePosixPath

from wayfindinglib.drivers.ekos.dawn_files import (
    DAWN_NAME,
    OPEN_NAME,
    SEND_NAME,
    end_night_commands,
    script_helpers,
)
from wayfindinglib.drivers.ekos.scheduler_lock import LOCK_NAME, SHELL

__all__ = [
    "BEFORE_SCHEDULE",
    "BETWEEN_SCRIPT",
    "CHANGE_NAME",
    "HOLD_S",
    "NEXT_SCHEDULE",
    "RESULT_NAME",
    "withdraw_files",
    "write_apply_script",
    "write_between_script",
]

BETWEEN_SCRIPT = "between-targets.sh"
"""The script that every job runs when its pictures end."""

CHANGE_NAME = "change"
"""Holds the id of the change that waits to be put in, or ``released``."""

RESULT_NAME = "change-result"
"""Holds the id of a change and how it ended: ``applied``, ``failed`` or
``late``."""

NEXT_SCHEDULE = "plan-next.esl"
"""The new list of a change, beside the send's schedule."""

BEFORE_SCHEDULE = "plan-before.esl"
"""The list as it was before the last change put in."""

HOLD_S = 60
"""The longest a job's end waits for a change to be put in, in seconds."""

_ALIVE_NAME = "change-alive"
"""The time the applying script last looked, so a job does not wait for one
that is gone."""

_BETWEEN_NAME = "change-between"
"""Written by a job's script while it waits."""

_STOPPED_NAME = "change-stopped"
"""Lets a job's script go on."""

_ALIVE_S = 15
"""An applying script silent for longer than this is gone."""


def write_between_script(folder: str) -> dict[str, str]:
    """Write the script that every job runs when its pictures end.

    It never fails, and it ends at once unless a change waits.

    Parameters
    ----------
    folder : `str`
        The fixed folder of the dark files on the telescope computer.

    Returns
    -------
    files : `dict` [`str`, `str`]
        The script by its path.
    """
    script = f"""#!/bin/sh
# Runs when a job's pictures end. Waits while a change of the night is put in.
# It does nothing when no change waits or anything it needs is missing.
cd {shlex.quote(folder)} 2>/dev/null || exit 0
id=$(cat {CHANGE_NAME} 2>/dev/null)
[ -n "$id" ] && [ "$id" != released ] || exit 0
beat=$(cat {_ALIVE_NAME} 2>/dev/null)
now=$(cut -d. -f1 /proc/uptime 2>/dev/null)
case "$beat" in ""|*[!0-9]*) exit 0 ;; esac
case "$now" in ""|*[!0-9]*) exit 0 ;; esac
age=$((now - beat))
[ "${{age#-}}" -le {_ALIVE_S} ] || exit 0
rm -f {_STOPPED_NAME} 2>/dev/null
echo "$id" 2>/dev/null > {_BETWEEN_NAME} || exit 0
n=0
while [ "$n" -lt {HOLD_S} ] && [ ! -e {_STOPPED_NAME} ]; do
    sleep 1
    n=$((n + 1))
done
rm -f {_BETWEEN_NAME} 2>/dev/null
exit 0
"""
    return {str(PurePosixPath(folder) / BETWEEN_SCRIPT): script}


def write_apply_script(
    folder: str, *, change_id: str, send_id: str, plan_folder: str, ends_night: bool = False
) -> dict[str, str]:
    """Write the script that puts one change in, and the mark of the change.

    Parameters
    ----------
    folder : `str`
        The fixed folder of the dark files on the telescope computer.
    change_id : `str`
        The id of the change, made of letters, digits, ``_`` and ``-``.
    send_id : `str`
        The id of the send that runs.
    plan_folder : `str`
        The folder of the send's plan files, which holds `NEXT_SCHEDULE`.
    ends_night : `bool`, optional
        Nothing is left to take after the running target: end the night, hold
        the darks and park, in place of loading a list.

    Returns
    -------
    files : `dict` [`str`, `str`]
        The mark and the script by their paths. The script is last.
    """
    plan = shlex.quote(plan_folder)
    end = end_night_commands(send_id)
    if ends_night:
        put_in = f"""{end}result applied"""
    else:
        put_in = f"""plan={plan}
cp "$plan/plan.esl" "$plan/{BEFORE_SCHEDULE}" && cp "$plan/{NEXT_SCHEDULE}" "$plan/plan.esl"
if load "$plan/plan.esl"; then
    result applied
else
    # The old plan goes on.
    cp "$plan/{BEFORE_SCHEDULE}" "$plan/plan.esl"
    result failed
    if ! load "$plan/plan.esl"; then
{end}    fi
fi"""
    script = f"""#!/bin/sh
# Puts a change of tonight's plan in when the running target ends.
cd {shlex.quote(folder)} 2>/dev/null || exit 0
{SHELL}{script_helpers()}
current() {{
    [ "$(cat {CHANGE_NAME} 2>/dev/null)" = {change_id} ] && [ "$(cat {SEND_NAME} 2>/dev/null)" = {send_id} ]
}}
result() {{ echo "{change_id} $1" > {RESULT_NAME}; }}
leave() {{ : > {_STOPPED_NAME}; rm -f {_ALIVE_NAME}; lock_free {LOCK_NAME} swap; exit 0; }}
load() {{
    call $scheduler org.kde.kstars.Ekos.Scheduler removeAllJobs
    [ "$(busctl --user -- call org.kde.kstars $scheduler org.kde.kstars.Ekos.Scheduler loadScheduler \\
        s "$1" 2>/dev/null)" = "b true" ] || return 1
    call $scheduler org.kde.kstars.Ekos.Scheduler start
    n=0
    until running; do
        [ "$n" -ge 30 ] && return 1
        sleep 1
        n=$((n + 1))
    done
}}

idle=0
while :; do
    current || exit 0
    # Time since the computer started, which a change of its clock leaves alone.
    cut -d. -f1 /proc/uptime > {_ALIVE_NAME}
    running || {{ result late; rm -f {_ALIVE_NAME}; exit 0; }}
    [ -e {_BETWEEN_NAME} ] && break
    # With no job under way, nothing can be cut short.
    case "$(value $scheduler Ekos.Scheduler currentJobName)" in
        '""'|"") idle=$((idle + 1)) ;;
        *) idle=0 ;;
    esac
    [ "$idle" -ge 3 ] && break
    sleep 2
done

lock_wait {LOCK_NAME} swap {HOLD_S} || {{ result failed; : > {_STOPPED_NAME}; rm -f {_ALIVE_NAME}; exit 0; }}
current || leave
[ "$(cat {DAWN_NAME} 2>/dev/null)" = {send_id} ] && {{ result late; leave; }}
echo {send_id} > {OPEN_NAME}
call $scheduler org.kde.kstars.Ekos.Scheduler stop
n=0
while running; do
    [ "$n" -ge 30 ] && {{ result failed; rm -f {OPEN_NAME}; leave; }}
    sleep 1
    n=$((n + 1))
done
# The script at the job's end goes on, and ends before the new list starts.
: > {_STOPPED_NAME}
n=0
while [ -e {_BETWEEN_NAME} ] && [ "$n" -lt {HOLD_S + 10} ]; do
    sleep 1
    n=$((n + 1))
done
sleep 2
current || {{ rm -f {OPEN_NAME}; leave; }}
# The end at dawn waits for the lock, and ends the night that is stopped.
[ "$(cat {DAWN_NAME} 2>/dev/null)" = {send_id} ] && {{ result late; leave; }}

{put_in}
rm -f {OPEN_NAME}
leave
"""
    place = PurePosixPath(folder)
    return {
        str(place / CHANGE_NAME): change_id,
        str(place / f"apply-{change_id}.sh"): script,
    }


def withdraw_files(folder: str) -> dict[str, str]:
    """Write the files that call off a change that waits.

    Parameters
    ----------
    folder : `str`
        The fixed folder of the dark files.

    Returns
    -------
    files : `dict` [`str`, `str`]
        The mark, and the word that lets a waiting job go on.
    """
    place = PurePosixPath(folder)
    return {str(place / CHANGE_NAME): "released", str(place / _STOPPED_NAME): ""}
