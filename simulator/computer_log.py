"""Purpose: Give the simulated telescope computer its own log and health file.

Description: The app reads the telescope computer's journal and the file of
its health recorder over SSH. The simulated computer is this computer, so
without a stand-in the app would read this computer's journal. A ``journalctl``
of the telescope computer's own answers instead: one start of the computer,
with nothing wrong in it. A written recorder file holds a few readings.
"""

import time
from pathlib import Path

__all__ = ["write_computer_log"]

_START_ID = "0" * 31 + "1"
#: The readings written to the recorder's file: volts, watt hours, degrees.
_READINGS = ((12.6, 0.0, 48.5), (12.4, 6.0, 55.0), (12.3, 14.0, 53.5))
#: Seconds between two of the written readings.
_READING_SPACING_S = 60


def write_computer_log(programs: Path, home: Path) -> None:
    """Write the stand-in ``journalctl`` and the recorder's file.

    Parameters
    ----------
    programs : `pathlib.Path`
        The folder of the telescope computer's own programs, which comes first
        on the PATH of each command.
    home : `pathlib.Path`
        The home folder of the simulated telescope computer.
    """
    started = int(time.time()) - len(_READINGS) * _READING_SPACING_S
    programs.mkdir(parents=True, exist_ok=True)
    program = programs / "journalctl"
    # One log entry, its two times filled in by the script.
    entry = (
        f'{{"_BOOT_ID":"{_START_ID}","__REALTIME_TIMESTAMP":"%s000000","__MONOTONIC_TIMESTAMP":"%s000000"}}'
    )
    program.write_text(
        "#!/bin/sh\n"
        "# The simulated telescope computer's journal (see computer_log.py).\n"
        'case "$*" in\n'
        f'  *--list-boots*) echo " 0 {_START_ID} simulated" ;;\n'
        '  *"-o cat"*) echo "simulated kernel log" ;;\n'
        '  *"-k -q -o json"*) : ;;\n'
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
            for index, (volts, energy, degrees) in enumerate(_READINGS)
        ),
        encoding="utf-8",
    )
