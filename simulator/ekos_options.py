"""Purpose: Give the KStars used for development the real telescope's options.

Description: ``python -m simulator.ekos_options`` writes the options of
`simulator.recorded_telescope.EKOS_OPTIONS` into the KStars on this computer
(the Flatpak), for the equipment that uses the simulated camera. Ekos then
refocuses, waits for the guiding and dithers as on the recorded nights.

It copies KStars's two files to a new folder first and prints where. To put
them back, run it with ``--restore <folder>``. It refuses to run while KStars
is open, because KStars writes its options when it closes. It never touches a
KStars on another computer.
"""

import argparse
import configparser
import json
import shutil
import sqlite3
import sys
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

import psutil

from simulator.device_settings import FILTER_WHEEL_SLOTS
from simulator.mount_driver import REAL_MOUNT
from simulator.phd2_launch import MOUNT_DEVICE
from simulator.recorded_telescope import EKOS_OPTIONS, EMPTY_SLOT_NAME, FILTER_WHEEL_NAMES
from simulator.telescope_ssh import FLATPAK_FOLDER

__all__ = ["apply_options", "kstars_is_open", "main", "name_devices", "restore", "save"]

#: The camera that marks the equipment of the simulator.
SIMULATED_CAMERA = "CCD Simulator"
SIMULATED_GUIDE_CAMERA = "Guide Simulator"
SIMULATED_WHEEL = "Filter Simulator"
#: The number under which an optical train keeps the settings of each tool.
TOOL_NUMBERS = {"Capture": "0", "Focus": "1", "Mount": "2", "Align": "3"}
#: The files that hold the options, below the folder of the Flatpak.
SETTINGS_FILE = Path("config") / "kstarsrc"
DATABASE_FILE = Path("data") / "kstars" / "userdb.sqlite"


def kstars_is_open() -> bool:
    """Say whether a KStars runs on this computer.

    Returns
    -------
    is_open : `bool`
        `True` when a program with that name runs.
    """
    return any(process.info["name"] == "kstars" for process in psutil.process_iter(["name"]))


def save(folder: Path, backups: Path) -> Path:
    """Copy the two files to a new folder.

    Parameters
    ----------
    folder : `pathlib.Path`
        The folder of the Flatpak KStars.
    backups : `pathlib.Path`
        Where the new folder goes.

    Returns
    -------
    saved : `pathlib.Path`
        The new folder.
    """
    saved = backups / f"{datetime.now():%Y-%m-%dT%H-%M-%S}"
    saved.mkdir(parents=True)
    for name in (SETTINGS_FILE, DATABASE_FILE):
        shutil.copy2(folder / name, saved / name.name)
    return saved


def restore(folder: Path, saved: Path) -> None:
    """Put saved files back.

    Parameters
    ----------
    folder : `pathlib.Path`
        The folder of the Flatpak KStars.
    saved : `pathlib.Path`
        A folder that `save` made.
    """
    for name in (SETTINGS_FILE, DATABASE_FILE):
        shutil.copy2(saved / name.name, folder / name)


def name_devices(folder: Path, mount: str) -> list[str]:
    """Name the simulator's mount, and what each filter focuses in.

    The real telescope focuses in Luminance also for Spectroscopy, because
    spectra are no stars that can be measured.

    Parameters
    ----------
    folder : `pathlib.Path`
        The folder of the Flatpak KStars.
    mount : `str`
        The INDI name of the mount.

    Returns
    -------
    changed : `list` [`str`]
        One line for each kind of change.
    """
    other = MOUNT_DEVICE if mount == REAL_MOUNT else REAL_MOUNT
    changed: list[str] = []
    with sqlite3.connect(folder / DATABASE_FILE) as database:
        found = 0
        trains = database.execute(
            "SELECT id, profile, mount, guider FROM opticaltrains WHERE camera IN (?, ?)",
            (SIMULATED_CAMERA, SIMULATED_GUIDE_CAMERA),
        ).fetchall()
        for number, profile, old_mount, old_guider in trains:
            names = [mount if name == other else name for name in (old_mount, old_guider)]
            found += names != [old_mount, old_guider]
            database.execute("UPDATE opticaltrains SET mount = ?, guider = ? WHERE id = ?", (*names, number))
            found += database.execute(
                "UPDATE driver SET label = ? WHERE label = ? AND profile = ?", (mount, other, profile)
            ).rowcount
        if found:
            changed.append(f"Mount: {other} -> {mount}")
        # KStars keeps a row for each slot, in the order of the slots. With
        # another number of rows it writes them all anew, without the locks.
        slots = [name for name, _short in FILTER_WHEEL_NAMES]
        slots += [EMPTY_SLOT_NAME] * (FILTER_WHEEL_SLOTS - len(slots))
        wanted = [(name, "Luminance" if name == "Spectroscopy" else "--") for name in slots]
        rows = database.execute(
            "SELECT id, Color, LockedFilter FROM filter WHERE Vendor = ? ORDER BY id", (SIMULATED_WHEEL,)
        ).fetchall()
        if [(name, locked) for _, name, locked in rows] != wanted:
            if len(rows) != len(wanted):
                database.execute("DELETE FROM filter WHERE Vendor = ?", (SIMULATED_WHEEL,))
                database.executemany(
                    "INSERT INTO filter (Vendor, Model, Type, Color, LockedFilter) VALUES (?, '', '', ?, ?)",
                    [(SIMULATED_WHEEL, *row) for row in wanted],
                )
            else:
                database.executemany(
                    "UPDATE filter SET Color = ?, LockedFilter = ? WHERE id = ?",
                    [(*row, number) for row, (number, _, _) in zip(wanted, rows, strict=True)],
                )
            changed.append("Filters: as on the telescope, and Spectroscopy focuses in Luminance")
    database.close()
    return changed


def apply_options(folder: Path, options: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Write the options.

    Parameters
    ----------
    folder : `pathlib.Path`
        The folder of the Flatpak KStars.
    options : `~collections.abc.Mapping`
        See `simulator.recorded_telescope.EKOS_OPTIONS`.

    Returns
    -------
    changed : `list` [`str`]
        One line for each option that got another value.
    """
    changed: list[str] = []
    with sqlite3.connect(folder / DATABASE_FILE) as database:
        rows = database.execute(
            "SELECT s.id, t.name, s.settings FROM opticaltrainsettings s "
            "JOIN opticaltrains t ON t.id = s.opticaltrain WHERE t.camera = ?",
            (SIMULATED_CAMERA,),
        ).fetchall()
        for number, train, text in rows:
            settings = json.loads(text)
            for tool, tool_number in TOOL_NUMBERS.items():
                kept = settings.setdefault(tool_number, {})
                for name, value in options.get(tool, {}).items():
                    if kept.get(name) != value:
                        changed.append(f"{train} {tool} {name}: {kept.get(name)} -> {value}")
                        kept[name] = value
            database.execute(
                "UPDATE opticaltrainsettings SET settings = ? WHERE id = ?", (json.dumps(settings), number)
            )
    database.close()

    path = folder / SETTINGS_FILE
    file = configparser.RawConfigParser(strict=False, delimiters=("=",))
    file.optionxform = str  # KStars's names have capital letters
    file.read(path, encoding="utf-8")
    for group, values in options.get("file", {}).items():
        if not file.has_section(group):
            file.add_section(group)
        for name, value in values.items():
            wanted = str(value).lower() if isinstance(value, bool) else str(value)
            if file.get(group, name, fallback=None) != wanted:
                changed.append(f"{group} {name}: {file.get(group, name, fallback=None)} -> {wanted}")
                file.set(group, name, wanted)
    with path.open("w", encoding="utf-8") as handle:
        file.write(handle, space_around_delimiters=False)
    return changed


def main(arguments: list[str] | None = None) -> int:
    """Run the program.

    Parameters
    ----------
    arguments : `list` [`str`], optional
        The command line. Default: ``sys.argv[1:]``.

    Returns
    -------
    status : `int`
        0 when it is done, 1 when it refused.
    """
    parser = argparse.ArgumentParser(description="Give the local KStars the real telescope's options.")
    parser.add_argument("--kstars", type=Path, default=Path.home() / FLATPAK_FOLDER, help="its folder")
    parser.add_argument(
        "--backups",
        type=Path,
        default=Path.home() / ".cache/astrometrics/kstars-options",
        help="for the copies",
    )
    parser.add_argument("--restore", type=Path, default=None, help="put the files of this folder back")
    parser.add_argument(
        "--mount",
        choices=("real", "indi"),
        default="indi",
        help="what plays the mount: INDI's telescope simulator (default) or the real mount's driver",
    )
    options = parser.parse_args(arguments)
    if kstars_is_open():
        sys.stderr.write("KStars is open. Close it first: it writes its options when it closes.\n")
        return 1
    if not (options.kstars / DATABASE_FILE).is_file() or not (options.kstars / SETTINGS_FILE).is_file():
        sys.stderr.write(f"There is no KStars in {options.kstars}.\n")
        return 1
    saved = save(options.kstars, options.backups)
    sys.stdout.write(f"Saved the present options in {saved}\n")
    if options.restore is not None:
        restore(options.kstars, options.restore)
        sys.stdout.write(f"Put back the options of {options.restore}\n")
        return 0
    mount = REAL_MOUNT if options.mount == "real" else MOUNT_DEVICE
    changed = name_devices(options.kstars, mount) + apply_options(options.kstars, EKOS_OPTIONS)
    sys.stdout.write("\n".join(changed or ["Nothing to change."]) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
