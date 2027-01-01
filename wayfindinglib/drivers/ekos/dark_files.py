"""Purpose: Write the files that take the calibration frames after a night.

Description: A night ends with its *calibration frames*. A *flat frame* is a
picture of an evenly lit surface, so you must put a light on the telescope
first. A *dark frame* is an exposure with no light on the sensor, and a *bias
frame* is the shortest such exposure. The camera has no shutter, so you must
cover the telescope for those two. After its last target Ekos parks the mount
and runs a queue of closing tasks. A plan with calibration frames names its
own queue: the usual park tasks, then a small script that waits. While it
waits the camera stays connected and cooled, and this app takes the frames
with the capture tool: the flats from one list, then the darks and biases from
another. No task written here disconnects a device, and the app keeps Ekos
from stopping after the queue (`observation.execution.standing_options`).

The names here still say "darks", as the files on the telescope computer do:
Ekos keeps the name of the queue for later runs, so it must not change.

The exposure of a flat is found by Ekos itself. It takes test pictures, which
it does not save, until one reaches the target level, and checks each flat
against it (``cameraprocess.cpp``, ``checkFlatCalibration``, KStars 3.8.3 and
3.8.6). The list gives the first exposure it tries. KStars 3.8.3 goes on for
ever when no exposure can reach the level, so the app watches and stops it
(`observation.execution.night_darks`).

The script stops waiting when the app releases it, or once every frame is
saved. It exits at once when nothing waits, so a later night that runs the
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
    "BIAS_EXPOSURE_S",
    "FLAT_SEQUENCE_NAME",
    "FOLDERS",
    "GO_ON_NAME",
    "HERE_NAME",
    "HOLDING_NAME",
    "OWN_QUEUE_NAME",
    "QUEUE_NAME",
    "ROWS_NAME",
    "SEQUENCE_NAME",
    "TAKEN_MARK",
    "WAITING_NAME",
    "CalibrationRow",
    "flat_sequence",
    "frame_folder",
    "read_rows",
    "write_darks",
]

QUEUE_NAME = "after-night.json"
"""The queue of closing tasks."""

SCRIPT_NAME = "wait-for-darks.sh"
"""The script that the queue waits on."""

SEQUENCE_NAME = "darks.esq"
"""The exposures of the darks and biases."""

FLAT_SEQUENCE_NAME = "flats.esq"
"""The exposures of the flats."""

FOLDERS = {"FLAT": "Flat", "DARK": "Dark", "BIAS": "Bias"}
"""The folder under the pictures folder that each frame type is saved in, in
the order they are taken. The download files them by these names."""

BIAS_EXPOSURE_S = 0.000032
"""The exposure written for a bias. The camera's driver takes its shortest
instead, whatever is written (INDI ``CCD::ISNewNumber``); 32 microseconds is
that of the ASI533MM Pro."""

_PREACTION_NONE = 1
"""Ekos's number for a calibration frame with nothing done before it."""

_FLAT_TOLERANCE_ADU = 1000
"""Written with a flat's target level. KStars 3.8.3 and 3.8.6 compare with
their own option instead, which is 1000 ADU as installed."""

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
class CalibrationRow:
    """Equal calibration frames: their settings and how many.

    ``exposure_s`` is that of each frame. For a flat with a ``target_adu`` it
    is only the first one tried: Ekos then finds the exposure itself.
    """

    exposure_s: float
    count: int
    gain: int | None = None
    offset: int | None = None
    binning: int = 1
    frame_type: str = "DARK"
    filter_name: str | None = None
    """The filter wheel's name for a flat's filter. `None` turns no filter."""
    target_adu: int | None = None
    """The mean level a flat is to reach, in ADU."""
    place: int = 0
    """The number of a flat row among the flat rows, from 1. It is part of the
    file names, so that each row's pictures can be counted."""


_LATER_FIELDS = ("frame_type", "filter_name", "target_adu", "place")
"""The fields a row of darks leaves out of its note."""


def frame_folder(pictures_path: str, send_id: str, frame_type: str = "DARK") -> str:
    """Give the folder that a send's frames of one type are saved in.

    Returns
    -------
    folder : `str`
        Inside the ``Flat``, ``Dark`` or ``Bias`` folder, which the download
        files by that name.
    """
    return str(PurePosixPath(pictures_path) / FOLDERS[frame_type] / send_id)


def _file_name(row: CalibrationRow) -> str:
    """Give the name of a row's files, without the send's folder.

    Returns
    -------
    name : `str`
        As Ekos reads it, with its placeholders.
    """
    if row.frame_type == "FLAT":
        return f"Flat{row.place}_%F_%e_%D"
    return f"{FOLDERS[row.frame_type]}_%e_%D"


def _flat_duration(row: CalibrationRow) -> str:
    """Write how Ekos takes a flat: to a level, or at the exposure given.

    Returns
    -------
    element : `str`
        The ``Calibration`` element; nothing for a dark or bias.
    """
    if row.frame_type != "FLAT":
        return ""
    how = "<Type>Manual</Type>"
    if row.target_adu is not None:
        how = (
            f"<Type>ADU</Type><Value>{row.target_adu:d}</Value>"
            f"<Tolerance>{_FLAT_TOLERANCE_ADU}</Tolerance><SkyFlat>false</SkyFlat>"
        )
    return (
        f"<Calibration><PreAction><Type>{_PREACTION_NONE}</Type></PreAction>"
        f"<FlatDuration dark='false'>{how}</FlatDuration></Calibration>\n"
    )


def _sequence(
    rows: Sequence[CalibrationRow],
    send_id: str,
    pictures_path: str,
    frame_size_px: tuple[int, int],
    temperature_c: float | None,
) -> str:
    """Write a sequence of calibration frames. Only a flat turns a filter.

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
        + (f"<Filter>{escape(row.filter_name)}</Filter>" if row.filter_name else "")
        + f"<Type>{FOLDERS[row.frame_type]}</Type><Count>{row.count}</Count><Delay>0</Delay>{cooled}\n"
        f"{camera_settings(row.gain, row.offset)}"
        f"{_flat_duration(row)}"
        "<GuideDitherPerJob>-1</GuideDitherPerJob>\n"
        f"<PlaceholderFormat>/{FOLDERS[row.frame_type]}/{send_id}/{_file_name(row)}</PlaceholderFormat>"
        "<PlaceholderSuffix>3</PlaceholderSuffix>\n"
        f"<FITSDirectory>{escape(pictures_path)}</FITSDirectory><UploadMode>0</UploadMode></Job>\n"
        for row in rows
    )
    return f"<?xml version='1.0' encoding='UTF-8'?>\n<SequenceQueue version='2.6'>\n{jobs}</SequenceQueue>\n"


def flat_sequence(
    rows: Sequence[CalibrationRow], *, send_id: str, pictures_path: str, frame_size_px: tuple[int, int]
) -> str:
    """Write the sequence of the flats. It leaves the cooler as it is.

    Parameters
    ----------
    rows : `~collections.abc.Sequence` [`CalibrationRow`]
        The flat rows, each with the frames still to take.
    send_id : `str`
        The id of the send.
    pictures_path : `str`
        The folder that pictures are saved under.
    frame_size_px : `tuple` [`int`, `int`]
        The width and height of the camera's sensor.

    Returns
    -------
    text : `str`
        The ``.esq`` document.
    """
    return _sequence(rows, send_id, pictures_path, frame_size_px, None)


def _script(folder: str, pictures_path: str, send_id: str, frames: int, kinds: Sequence[str]) -> str:
    """Write the script that waits for the calibration frames.

    Returns
    -------
    text : `str`
        A shell script.
    """
    saved_in = " ".join(shlex.quote(frame_folder(pictures_path, send_id, kind)) for kind in kinds)
    return f"""#!/bin/sh
# Keeps the camera connected and cooled until the darks are taken or given up.
cd {shlex.quote(folder)} || exit 0
waits() {{ [ "$(cat {WAITING_NAME} 2>/dev/null)" = {send_id} ]; }}
waits || exit 0
echo {send_id} > {HOLDING_NAME}
waited=0
while waits && [ ! -e {GO_ON_NAME} ]; do
    if [ "$(find {saved_in} -name '*.fits' 2>/dev/null | wc -l)" -ge {frames} ]; then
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
    rows: Sequence[CalibrationRow],
    *,
    folder: str,
    send_id: str,
    pictures_path: str,
    frame_size_px: tuple[int, int],
    own_tasks: Sequence[dict] = (),
    temperature_c: float | None = None,
) -> dict[str, str]:
    """Write the files that hold a night open for its calibration frames.

    Parameters
    ----------
    rows : `~collections.abc.Sequence` [`CalibrationRow`]
        The calibration rows of the night, equal ones merged.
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
        The sensor temperature to cool to before the darks and biases. `None`
        leaves the cooler as it is.

    Returns
    -------
    files : `dict` [`str`, `str`]
        The text of each file by its path.
    """
    place = PurePosixPath(folder)
    script = str(place / SCRIPT_NAME)
    order = list(FOLDERS)
    rows = sorted(rows, key=lambda row: order.index(row.frame_type))
    flats = [row for row in rows if row.frame_type == "FLAT"]
    covered = [row for row in rows if row.frame_type != "FLAT"]
    files = {}
    if covered:
        files[str(place / SEQUENCE_NAME)] = _sequence(
            covered, send_id, pictures_path, frame_size_px, temperature_c
        )
    if flats:
        files[str(place / FLAT_SEQUENCE_NAME)] = flat_sequence(
            flats, send_id=send_id, pictures_path=pictures_path, frame_size_px=frame_size_px
        )
    kinds = [kind for kind in order if any(row.frame_type == kind for row in rows)]
    frames = sum(row.count for row in rows)
    noted = [
        {
            name: value
            for name, value in asdict(row).items()
            if name not in _LATER_FIELDS or value != getattr(CalibrationRow, name)
        }
        for row in rows
    ]
    return files | {
        str(place / ROWS_NAME): json.dumps(noted),
        script: _script(folder, pictures_path, send_id, frames, kinds),
        str(place / QUEUE_NAME): _queue(script, own_tasks),
        str(place / WAITING_NAME): send_id,
    }


def read_rows(text: str) -> list[CalibrationRow]:
    """Read back the rows that `write_darks` noted.

    Parameters
    ----------
    text : `str`
        The content of `ROWS_NAME`.

    Returns
    -------
    rows : `list` [`CalibrationRow`]
        The rows; none when the text is not such a note.
    """
    if not re.match(r"\s*\[", text):
        return []
    return [CalibrationRow(**row) for row in json.loads(text)]
