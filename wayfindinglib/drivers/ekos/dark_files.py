"""Purpose: Write the files that take the dark frames at the end of a night.

Description: A *dark frame* is an exposure with no light on the sensor. The
camera has no shutter, so you must cover the telescope first. After its last
target Ekos parks the mount and runs a queue of closing tasks. A plan with
darks names its own queue: the usual park tasks, then a small script that
waits. While it waits the camera stays connected and cooled, and this app
takes the darks with the capture tool. No task written here disconnects a
device, and the app keeps Ekos from stopping after the queue
(`observation.execution.standing_options`).

The script stops waiting when the app releases it, or once every dark is
saved. It exits at once when no darks wait, so a later night that runs the
same queue is not held.

Each file has a fixed place, because Ekos keeps the name of the queue for
later runs.
"""

import json
import re
import shlex
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from xml.sax.saxutils import escape

from wayfindinglib.drivers.ekos.plan_files import camera_settings

__all__ = [
    "GO_ON_NAME",
    "HERE_NAME",
    "HOLDING_NAME",
    "OWN_QUEUE_NAME",
    "QUEUE_NAME",
    "ROWS_NAME",
    "SEQUENCE_NAME",
    "TAKEN_MARK",
    "WAITING_NAME",
    "DarkRow",
    "dark_folder",
    "merge_darks",
    "read_rows",
    "write_darks",
]

QUEUE_NAME = "after-night.json"
"""The queue of closing tasks."""

SCRIPT_NAME = "wait-for-darks.sh"
"""The script that the queue waits on."""

SEQUENCE_NAME = "darks.esq"
"""The exposures of the darks."""

ROWS_NAME = "darks.json"
"""The same, for this app to read back."""

WAITING_NAME = "waiting"
"""Holds the id of the send whose darks wait, or ``released``. A word and a
colon before the id say how the wait ended."""

TAKEN_MARK = "taken"
"""The word for darks that are all saved."""

HOLDING_NAME = "holding"
"""Written by the script while it waits, with the id of the send."""

HERE_NAME = "here"
"""Holds the id of a send whose darks no closing waits for: the app took the
night there itself, and ends it."""

OWN_QUEUE_NAME = "your-shutdown.json"
"""Keeps your own shutdown setting while the darks queue takes its place."""

GO_ON_NAME = "go-on"
"""Written to let a closing that is not the end of the night go on."""

_SLICE_SECONDS = 3000
"""How long one run of the script waits. KStars allows a script task an hour
at most, so the wait is made of many runs that each end well within it."""

_SLICES = 72
"""Runs of the script in the queue: two and a half days, so that you can take
the darks the next day. You end the wait with Resume or Stop. Ekos works
through the runs that are left one by one, so more of them hold up the closing:
with 720 it took 40 seconds."""


@dataclass(frozen=True)
class DarkRow:
    """Equal dark frames: their settings and how many."""

    exposure_s: float
    count: int
    gain: int | None = None
    offset: int | None = None
    binning: int = 1


def merge_darks(rows: Sequence[DarkRow]) -> list[DarkRow]:
    """Take equal darks once, with the largest count asked for.

    Parameters
    ----------
    rows : `~collections.abc.Sequence` [`DarkRow`]
        The dark rows of every target.

    Returns
    -------
    rows : `list` [`DarkRow`]
        One row for each exposure, gain, offset and binning.
    """
    merged: dict[tuple[float, int | None, int | None, int], DarkRow] = {}
    for row in rows:
        key = (row.exposure_s, row.gain, row.offset, row.binning)
        if key not in merged or row.count > merged[key].count:
            merged[key] = row
    return list(merged.values())


def dark_folder(pictures_path: str, send_id: str) -> str:
    """Give the folder that a send's darks are saved in.

    Returns
    -------
    folder : `str`
        Inside the ``Dark`` folder, which the download files as darks.
    """
    return str(PurePosixPath(pictures_path) / "Dark" / send_id)


def _sequence(
    rows: Sequence[DarkRow],
    send_id: str,
    pictures_path: str,
    frame_size_px: tuple[int, int],
    temperature_c: float | None,
) -> str:
    """Write the sequence of the darks. It turns no filter.

    Returns
    -------
    text : `str`
        The ``.esq`` document.
    """
    width, height = frame_size_px
    cooled = "" if temperature_c is None else f"<Temperature force='true'>{temperature_c:g}</Temperature>"
    jobs = "".join(
        f"<Job><Exposure>{row.exposure_s:g}</Exposure><Encoding>FITS</Encoding>"
        f"<Binning><X>{row.binning}</X><Y>{row.binning}</Y></Binning>\n"
        f"<Frame><X>0</X><Y>0</Y><W>{width}</W><H>{height}</H></Frame>"
        f"<Type>Dark</Type><Count>{row.count}</Count><Delay>0</Delay>{cooled}\n"
        f"{camera_settings(row.gain, row.offset)}"
        "<GuideDitherPerJob>-1</GuideDitherPerJob>\n"
        f"<PlaceholderFormat>/Dark/{send_id}/Dark_%e_%D</PlaceholderFormat>"
        "<PlaceholderSuffix>3</PlaceholderSuffix>\n"
        f"<FITSDirectory>{escape(pictures_path)}</FITSDirectory><UploadMode>0</UploadMode></Job>\n"
        for row in rows
    )
    return f"<?xml version='1.0' encoding='UTF-8'?>\n<SequenceQueue version='2.6'>\n{jobs}</SequenceQueue>\n"


def _script(folder: str, pictures_path: str, send_id: str, frames: int) -> str:
    """Write the script that waits for the darks.

    Returns
    -------
    text : `str`
        A shell script.
    """
    darks = shlex.quote(dark_folder(pictures_path, send_id))
    return f"""#!/bin/sh
# Keeps the camera connected and cooled until the darks are taken or given up.
cd {shlex.quote(folder)} || exit 0
waits() {{ [ "$(cat {WAITING_NAME} 2>/dev/null)" = {send_id} ]; }}
waits || exit 0
echo {send_id} > {HOLDING_NAME}
waited=0
while waits && [ ! -e {GO_ON_NAME} ]; do
    if [ "$(find {darks} -name '*.fits' 2>/dev/null | wc -l)" -ge {frames} ]; then
        # The runs still in the queue then end at once.
        echo {TAKEN_MARK}:{send_id} > {WAITING_NAME}
        break
    fi
    # The next task in the queue goes on waiting.
    [ "$waited" -ge {_SLICE_SECONDS} ] && exit 0
    sleep 5
    waited=$((waited + 5))
done
rm -f {HOLDING_NAME}
exit 0
"""


def _queue(script: str, own_tasks: Sequence[dict]) -> str:
    """Write the queue: the mount's park, the wait, then the other tasks.

    Parameters
    ----------
    script : `str`
        The waiting script.
    own_tasks : `~collections.abc.Sequence` [`dict`]
        The tasks that close the telescope without darks. A park of the mount
        among them is left out, since it is parked already, and a dust cap
        closes before the wait.

    Returns
    -------
    text : `str`
        A collection of tasks, as KStars reads it.
    """

    def task(name: str, parameters: dict) -> dict:
        """Make one task of a collection.

        Returns
        -------
        task : `dict`
            The task.
        """
        return {"template_id": name, "device": "", "failure_action": 2, "parameters": parameters}

    before = [item for item in own_tasks if item.get("template_id") == "dustcap_park"]
    after = [item for item in own_tasks if item.get("template_id") not in ("dustcap_park", "mount_park")]
    wait = task("script_execute", {"script_path": script, "timeout": 3600})
    return json.dumps(
        {
            "name": "Astrometrics Shutdown Tasks",
            "description": "Park, wait for the dark frames, then close",
            "version": "1.0",
            "tasks": [
                *before,
                task("mount_park", {"wait_timeout": 60}),
                *[wait] * _SLICES,
                # The camera stayed connected for the darks.
                *after,
            ],
        },
        indent=1,
    )


def write_darks(
    rows: Sequence[DarkRow],
    *,
    folder: str,
    send_id: str,
    pictures_path: str,
    frame_size_px: tuple[int, int],
    own_tasks: Sequence[dict] = (),
    temperature_c: float | None = None,
) -> dict[str, str]:
    """Write the files that hold a night open for its darks.

    Parameters
    ----------
    rows : `~collections.abc.Sequence` [`DarkRow`]
        The darks of the night, merged.
    folder : `str`
        The fixed folder for these files on the telescope computer.
    send_id : `str`
        The id of the send, made of letters, digits, ``_`` and ``-``.
    pictures_path : `str`
        The folder that pictures are saved under.
    frame_size_px : `tuple` [`int`, `int`]
        The width and height of the camera's sensor.
    own_tasks : `~collections.abc.Sequence` [`dict`], optional
        The other closing tasks, run after the darks.
    temperature_c : `float`, optional
        The sensor temperature to cool to first. `None` leaves the cooler as
        it is.

    Returns
    -------
    files : `dict` [`str`, `str`]
        The text of each file by its path.
    """
    place = PurePosixPath(folder)
    script = str(place / SCRIPT_NAME)
    return {
        str(place / SEQUENCE_NAME): _sequence(rows, send_id, pictures_path, frame_size_px, temperature_c),
        str(place / ROWS_NAME): json.dumps([asdict(row) for row in rows]),
        script: _script(folder, pictures_path, send_id, sum(row.count for row in rows)),
        str(place / QUEUE_NAME): _queue(script, own_tasks),
        str(place / WAITING_NAME): send_id,
    }


def read_rows(text: str) -> list[DarkRow]:
    """Read back the darks that `write_darks` noted.

    Parameters
    ----------
    text : `str`
        The content of `ROWS_NAME`.

    Returns
    -------
    rows : `list` [`DarkRow`]
        The rows; none when the text is not such a note.
    """
    if not re.match(r"\s*\[", text):
        return []
    return [DarkRow(**row) for row in json.loads(text)]
