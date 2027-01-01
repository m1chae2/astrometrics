"""Purpose: Give the simulated telescope computer its own log and health file.

Description: The app reads the telescope computer's journal and the file of
its health recorder over SSH. The simulated computer is this computer, so
without a stand-in the app would read this computer's journal. A ``journalctl``
of the telescope computer's own answers instead: one start of the computer,
with nothing wrong in it. A written recorder file holds a few readings.

With the fault ``computer-faults`` of `simulator.trouble`, the journal tells
of a bad night: the computer started twice, the guide camera's USB cable
slipped, and the voltage was low once. The last reading is low too.
"""

import time
from pathlib import Path

__all__ = ["write_computer_log"]

_START_ID = "0" * 31 + "1"
#: The readings written to the recorder's file: volts, watt hours, degrees.
_READINGS = ((12.6, 0.0, 48.5), (12.4, 6.0, 55.0), (12.3, 14.0, 53.5))
#: The reading added for a bad night.
_LOW_READING = (11.4, 21.0, 54.0)
#: The earlier start of a bad night: its id, and how long before the other one
#: it ended and how long it had run then, in seconds.
_EARLIER_ID = "0" * 31 + "2"
_EARLIER_ENDED_S = 60
_EARLIER_RAN_S = 120
#: What the journal says on a bad night, each with its second of the last
#: start. The words are the kernel's on the real telescope computer.
_BAD_LINES = (
    (5, "usb 1-1.3: Product: ASI120MC-S"),
    (70, "usb 1-1.3: USB disconnect, device number 6"),
    (95, "hwmon hwmon1: Undervoltage detected!"),
)
#: Seconds between two of the written readings.
_READING_SPACING_S = 60


def _entry(start_id: str, clock: int | str, running: int | str, message: str | None = None) -> str:
    """Write one log entry as ``journalctl -o json`` does.

    Parameters
    ----------
    start_id : `str`
        The id of the computer's start.
    clock, running : `int` or `str`
        The time and how long the computer had run, in seconds, or ``%s``.
    message : `str`, optional
        What it says.

    Returns
    -------
    entry : `str`
        One line of JSON.
    """
    said = "" if message is None else f',"MESSAGE":"{message}"'
    return (
        f'{{"_BOOT_ID":"{start_id}","__REALTIME_TIMESTAMP":"{clock}000000",'
        f'"__MONOTONIC_TIMESTAMP":"{running}000000"{said}}}'
    )


def write_computer_log(programs: Path, home: Path, *, bad_night: bool = False) -> None:
    """Write the stand-in ``journalctl`` and the recorder's file.

    Parameters
    ----------
    programs : `pathlib.Path`
        The folder of the telescope computer's own programs, which comes first
        on the PATH of each command.
    home : `pathlib.Path`
        The home folder of the simulated telescope computer.
    bad_night : `bool`, optional
        Whether the log tells of a restart, a lost device and low voltage.
    """
    readings = (*_READINGS, _LOW_READING) if bad_night else _READINGS
    started = int(time.time()) - len(readings) * _READING_SPACING_S
    programs.mkdir(parents=True, exist_ok=True)
    program = programs / "journalctl"
    # Its two times are filled in by the script.
    entry = _entry(_START_ID, "%s", "%s")
    lines = [_entry(_START_ID, started + second, second, said) for second, said in _BAD_LINES]
    kernel_lines = "printf '%s\\n' " + " ".join(f"'{line}'" for line in lines) if bad_night else ":"
    earlier = _entry(_EARLIER_ID, started - _EARLIER_ENDED_S, _EARLIER_RAN_S)
    earlier_start = f'echo "-1 {_EARLIER_ID} simulated"; ' if bad_night else ""
    program.write_text(
        "#!/bin/sh\n"
        "# The simulated telescope computer's journal (see computer_log.py).\n"
        'case "$*" in\n'
        f'  *--list-boots*) {earlier_start}echo " 0 {_START_ID} simulated" ;;\n'
        '  *"-o cat"*) echo "simulated kernel log" ;;\n'
        f"  *\"-b {_EARLIER_ID} -n 1 -q\"*) echo '{earlier}' ;;\n"
        f'  *"-b {_EARLIER_ID}"*) : ;;\n'
        f'  *"-k -q -o json"*) {kernel_lines} ;;\n'
        '  *"-n 1 -q -o json"*)\n'
        "    now=$(date +%s)\n"
        f'    printf \'{entry}\\n\' "$now" "$((now - {started}))" ;;\n'
        "esac\n",
        encoding="utf-8",
    )
    program.chmod(0o755)
    record = home / ".local" / "share" / "astrometrics-health" / "health.csv"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(
        "".join(
            f"{started + index * _READING_SPACING_S},{index * _READING_SPACING_S},{_START_ID},"
            f"{volts},{energy},{degrees}\n"
            for index, (volts, energy, degrees) in enumerate(readings)
        ),
        encoding="utf-8",
    )
