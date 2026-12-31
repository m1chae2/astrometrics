"""Purpose: End a night on the telescope computer when full darkness ends.

Description: Ekos cannot end a job that takes a set number of pictures at a
set time (KStars 3.8.3, ``kstars/ekos/scheduler``). A completion time makes it
repeat the sequence until then (``schedulerprocess.cpp``, ``findNextJob``).
Its twilight limit only puts a job off: the scheduler looks a day ahead for
the next time the job may run (``schedulerjob.cpp``, ``calculateNextTime``),
so it would open the telescope again the next evening. A script's exit code
ends nothing either (``capture/cameraprocess.cpp``, ``scriptFinished``).

So the app starts a small script on the telescope computer. It counts the
seconds until the dark ends, so a wrong clock there does not move the end,
and it runs with this computer switched off. At dawn, while a night of its
send still runs:

1. A picture that is nearly done may finish, for at most `LAST_PICTURE_S`.
   A longer one is cut: its sky has brightened, and every further second
   spoils it more.
2. The schedule is stopped, then the camera, the guider and any slew. The
   pictures that were not taken stay planned.
3. Darks that the night holds are marked as waiting for you, as after a night
   of darks alone.
4. Once the guider has stopped, the mount is parked. A guide pulse during a
   park can cancel part of it.

The script does nothing for a night that already ended, or after a Stop or a
new night, which leave another text in `SEND_NAME`.
"""

import shlex
from pathlib import PurePosixPath

from wayfindinglib.drivers.ekos.dark_files import HERE_NAME, HOLDING_NAME, WAITING_NAME

__all__ = ["LAST_PICTURE_S", "SCRIPT_NAME", "SEND_NAME", "write_dawn_script"]

SCRIPT_NAME = "end-at-dawn.sh"
"""The script that waits for the end of the dark."""

SEND_NAME = "dawn-send"
"""Holds the id of the send whose night ends at dawn. Another text there, and
the script of an earlier send does nothing."""

LAST_PICTURE_S = 60
"""The longest the end waits for the picture under way, in seconds."""

_GUIDER_STOP_S = 30
"""The longest the park waits for the guider to stop, in seconds."""


def write_dawn_script(folder: str, send_id: str) -> dict[str, str]:
    """Write the files that end a send's night at dawn.

    Run the script with the seconds until the dark ends as its argument.

    Parameters
    ----------
    folder : `str`
        The fixed folder of the dark files on the telescope computer.
    send_id : `str`
        The id of the send, made of letters, digits, ``_`` and ``-``.

    Returns
    -------
    files : `dict` [`str`, `str`]
        The text of the token and of the script, by path. The script is last.
    """
    place = PurePosixPath(folder)
    script = f"""#!/bin/sh
# Ends the night when full darkness ends, also with the app switched off.
cd {shlex.quote(folder)} || exit 0
sleep "$1"
[ "$(cat {SEND_NAME} 2>/dev/null)" = {send_id} ] || exit 0

call() {{ busctl --user -- call org.kde.kstars "$@" >/dev/null 2>&1; }}
value() {{ busctl --user get-property org.kde.kstars "$1" "org.kde.kstars.$2" "$3" 2>/dev/null \\
    | awk '{{print $2}}'; }}
scheduler=/KStars/Ekos/Scheduler
capture=/KStars/Ekos/Capture
guide=/KStars/Ekos/Guide
mount=/KStars/Ekos/Mount

# 1 is starting, 2 running, 3 paused. With any other, no night is running:
# Ekos then closes it by itself, or somebody stopped it.
case "$(value $scheduler Ekos.Scheduler status)" in 1|2|3) ;; *) exit 0 ;; esac

call $capture org.kde.kstars.Ekos.Capture pause
n=0
while [ "$(value $capture Ekos.Capture status)" = 3 ] && [ "$n" -lt {LAST_PICTURE_S} ]; do
    sleep 1
    n=$((n + 1))
done

call $scheduler org.kde.kstars.Ekos.Scheduler stop
call $capture org.kde.kstars.Ekos.Capture abort s ''
call /KStars/Ekos/Align org.kde.kstars.Ekos.Align abort
call $guide org.kde.kstars.Ekos.Guide abort
call $mount org.kde.kstars.Ekos.Mount abort

# The darks of the night, if any, now wait for you.
if [ "$(cat {WAITING_NAME} 2>/dev/null)" = {send_id} ]; then
    echo {send_id} > {HOLDING_NAME}
    echo {send_id} > {HERE_NAME}
fi

# 0 to 2 and 10: the guider does not guide, or is not there (3).
n=0
while [ "$n" -lt {_GUIDER_STOP_S} ]; do
    case "$(value $guide Ekos.Guide status)" in 0|1|2|3|10|"") break ;; esac
    sleep 1
    n=$((n + 1))
done

call $mount org.kde.kstars.Ekos.Mount park
# 1 is parked. A park that did not take is sent once more.
sleep 60
[ "$(value $mount Ekos.Mount parkStatus)" = 1 ] || call $mount org.kde.kstars.Ekos.Mount park
exit 0
"""
    return {str(place / SEND_NAME): send_id, str(place / SCRIPT_NAME): script}
