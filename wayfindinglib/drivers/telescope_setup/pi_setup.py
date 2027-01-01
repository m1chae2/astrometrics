#!/usr/bin/env python3
"""Purpose: Fill in what a new telescope computer is still missing.

Description: Astrometrics puts this file on the telescope computer and runs
it there with that computer's own Python, so it uses the standard library
only. It sets up PHD2 (the guiding program) and Ekos (the part of KStars that
runs the telescope): a PHD2 profile for the guide camera and the mount, PHD2
opening with the desktop, the Ekos profile guiding with PHD2, and focusing
through the Luminance filter.

Each item is filled only when it is missing. What was filled, or found
already set, is written to ``filled.json`` and never looked at again, so that
what you change or remove stays so. A copy of each file is kept before it
first changes. A file is changed only while its program is closed: KStars
writes its database itself, and PHD2 writes its file again when it quits.
What had to wait is filled at a later run, or by itself when the computer
starts, before KStars opens (``health_recorder.sh boot``).

The app writes the values to fill in, from its equipment, to
``values.json``.

Use::

    pi_setup.py status          # the Ekos equipment, and what is noted
    pi_setup.py apply           # fill what is missing and can be filled now
    pi_setup.py note ITEM...    # note items that the app saw to itself
"""

import json
import os
import shutil
import sqlite3
import sys
from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path
from typing import Any

HAND_MADE_AUTOSTART = "[Desktop Entry]\nType=Application\nName=PHD2\nExec=/usr/bin/phd2\n"
"""The autostart entry that was made by hand before the app did this. It does
not clear what a power cut leaves behind, so it is replaced, once."""

_NO_PROFILE = ("", "Simulators")
"""The Ekos profile names that are no equipment profile of yours."""

_UNSET = (None, "", "--")
"""How KStars says that a filter is not set."""


class Computer:
    """The telescope computer's files and running programs.

    Parameters
    ----------
    environment : `~collections.abc.Mapping`
        ``HOME``, and in tests ``SETUP_ROOT`` in place of ``/`` and
        ``SETUP_PROC`` in place of ``/proc``.
    """

    def __init__(self, environment: Mapping[str, str]) -> None:
        self.home = Path(environment["HOME"])
        self.root = Path(environment.get("SETUP_ROOT", "/"))
        self.proc = Path(environment.get("SETUP_PROC", "/proc"))
        self.program_path = environment.get("PATH")
        folder = self.home / ".local/share/astrometrics-setup"
        self.values_file = folder / "values.json"
        self.note_file = folder / "filled.json"
        self.phd2_file = self.home / ".PHDGuidingV2"
        self.phd2_start = self.home / ".local/bin/astrometrics-phd2"
        self.autostart = self.home / ".config/autostart/phd2.desktop"
        self.database = self.home / ".local/share/kstars/userdb.sqlite"
        self.kstars_settings = self.home / ".config/kstarsrc"

    def runs(self, *names: str) -> bool:
        """Say whether a program of one of these names runs.

        Returns
        -------
        runs : `bool`
            Whether one does.
        """
        for entry in self.proc.glob("[0-9]*/comm"):
            try:
                if entry.read_text(encoding="utf-8").strip() in names:
                    return True
            except OSError:
                continue
        return False

    def values(self) -> dict[str, Any]:
        """Give the values the app wrote.

        Returns
        -------
        values : `dict`
            Empty before the app wrote any.
        """
        return read_json(self.values_file)

    def noted(self) -> dict[str, str]:
        """Give the items that are done for good.

        Returns
        -------
        noted : `dict` [`str`, `str`]
            The day each was filled or found, by item.
        """
        return read_json(self.note_file)

    def note(self, *items: str) -> None:
        """Keep that items are done, so that they are never filled again."""
        noted = self.noted()
        for item in items:
            noted.setdefault(item, date.today().isoformat())
        self.note_file.parent.mkdir(parents=True, exist_ok=True)
        partial = self.note_file.with_name(self.note_file.name + ".part")
        partial.write_text(json.dumps(noted, indent=1, sort_keys=True), encoding="utf-8")
        partial.replace(self.note_file)

    def keep_copy(self, path: Path) -> None:
        """Keep a file as it was before this program first changed it."""
        copy = path.with_name(path.name + ".before-astrometrics")
        if path.is_file() and not copy.exists():
            shutil.copy2(path, copy)

    def write(self, path: Path, text: str) -> None:
        """Change a file, whole or not at all, after keeping a copy."""
        self.keep_copy(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(path.name + ".part")
        partial.write_text(text, encoding="utf-8")
        if path.exists():
            shutil.copymode(path, partial)
        partial.replace(path)


def read_json(path: Path) -> dict[str, Any]:
    """Read a file of this program or the app.

    Returns
    -------
    content : `dict`
        Empty without the file.
    """
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def read_text(path: Path) -> str:
    """Read a text file.

    Returns
    -------
    text : `str`
        Empty without the file.
    """
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def read_groups(text: str) -> dict[str, dict[str, str]]:
    """Read ``[group]`` and ``key=value`` lines, as PHD2 and KStars write.

    Returns
    -------
    groups : `dict`
        The keys of each group. The lines before the first group are under
        ``""``.
    """
    groups: dict[str, dict[str, str]] = {"": {}}
    current = ""
    for line in text.splitlines():
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1]
            groups.setdefault(current, {})
        elif "=" in line:
            key, _, value = line.partition("=")
            groups[current][key] = value
    return groups


def set_key(text: str, group: str, key: str, value: str) -> str:
    """Change a key where a group has it.

    Returns
    -------
    text : `str`
        The text, unchanged when the group does not have the key.
    """
    lines = text.splitlines()
    current = ""
    for number, line in enumerate(lines):
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1]
        elif current == group and line.partition("=")[0] == key:
            lines[number] = f"{key}={value}"
    return "\n".join(lines) + "\n"


def _phd2_profiles(groups: Mapping[str, Any]) -> list[int]:
    """List the numbers of PHD2's profiles.

    Returns
    -------
    numbers : `list` [`int`]
        In order.
    """
    parts = (name.split("/") for name in groups)
    return sorted({int(part[1]) for part in parts if part[0] == "profile" and len(part) > 1})


def _uses_camera(groups: Mapping[str, Mapping[str, str]], number: int, camera: str) -> bool:
    """Say whether a PHD2 profile guides with a camera.

    Returns
    -------
    uses : `bool`
        Whether it does, through INDI or through a driver that names it.
    """
    chosen = groups.get(f"profile/{number}/camera", {}).get("LastMenuChoice", "")
    indi = groups.get(f"profile/{number}/indi", {}).get("INDIcam")
    return camera in chosen or (chosen.startswith("INDI") and indi == camera)


def add_phd2_profile(text: str, settings: Mapping[str, Any]) -> str:
    """Add a PHD2 profile for the guide camera and the mount.

    PHD2 is set to use it only when its present profile has no camera. Its
    server, which Ekos speaks to, is turned on unless you turned it off.

    Parameters
    ----------
    text : `str`
        PHD2's file; empty when PHD2 never ran.
    settings : `~collections.abc.Mapping`
        ``name``, ``camera`` and ``mount`` (INDI names), ``focal_length_mm``,
        ``pixel_size_um``, ``exposure_ms``, ``calibration_step_ms``,
        ``dec_aggression``, ``dec_fast_switch`` and ``indi_port``.

    Returns
    -------
    text : `str`
        The new file.
    """
    groups = read_groups(text)
    numbers = _phd2_profiles(groups)
    number = max(numbers, default=0) + 1
    names = {groups.get(f"profile/{other}", {}).get("name") for other in numbers}
    name = settings["name"]
    if name in names:
        name = f"{name} (Astrometrics)"
    lines = text.splitlines() or ["ConfigVersion=2001"]
    first = next((place for place, line in enumerate(lines) if line.startswith("[")), len(lines))
    head, rest = lines[:first], lines[first:]
    present = groups[""].get("currentProfile", "")
    chosen = groups.get(f"profile/{present}/camera", {}).get("LastMenuChoice", "None")
    if chosen in ("", "None"):
        head = [line for line in head if not line.startswith("currentProfile=")]
        head.append(f"currentProfile={number}")
    if "ServerMode" not in groups[""]:
        head.append("ServerMode=1")
    base = f"profile/{number}"
    block = f"""[{base}]
name={name}
ExposureDurationMs={settings["exposure_ms"]}
AutoLoadCalibration=1
[{base}/frame]
focalLength={round(settings["focal_length_mm"])}
[{base}/camera]
LastMenuChoice=INDI Camera
pixelsize={settings["pixel_size_um"]:g}
[{base}/scope]
LastMenuChoice=INDI Mount
LastAuxMenuChoice=None
CalibrationDuration={settings["calibration_step_ms"]}
YGuideAlgorithm=4
[{base}/scope/GuideAlgorithm/Y/ResistSwitch]
aggression={settings["dec_aggression"]:g}
fastSwitch={settings["dec_fast_switch"]}
[{base}/stepguider]
LastMenuChoice=None
[{base}/rotator]
LastMenuChoice=None
[{base}/indi]
INDIhost=localhost
INDIport={settings["indi_port"]}
INDIcam={settings["camera"]}
INDIcam_ccd=0
INDImount={settings["mount"]}"""
    return "\n".join([*head, *rest, *block.splitlines()]) + "\n"


def phd2_profile(computer: Computer) -> str:
    """Give PHD2 a profile for the guide camera and the mount.

    Returns
    -------
    state : `str`
        ``noted``, ``found``, ``filled`` or ``waiting: why``.
    """
    if "phd2_profile" in computer.noted():
        return "noted"
    settings = computer.values().get("phd2")
    if not settings:
        return "waiting: the guide camera and the mount are not known yet"
    text = read_text(computer.phd2_file)
    groups = read_groups(text)
    if any(_uses_camera(groups, number, settings["camera"]) for number in _phd2_profiles(groups)):
        computer.note("phd2_profile")
        return "found"
    if computer.runs("phd2", "phd2.bin"):
        return "waiting: PHD2 is open"
    computer.write(computer.phd2_file, add_phd2_profile(text, settings))
    computer.note("phd2_profile")
    return "filled"


def _another_starts_phd2(computer: Computer) -> bool:
    """Say whether another autostart entry already starts PHD2.

    Returns
    -------
    starts : `bool`
        Whether one of yours or of the system does.
    """
    for folder in (computer.autostart.parent, computer.root / "etc/xdg/autostart"):
        for entry in folder.glob("*.desktop"):
            if entry == computer.autostart:
                continue
            lines = entry.read_text(encoding="utf-8", errors="replace").splitlines()
            if any(line.startswith("Exec=") and "phd2" in line.lower() for line in lines):
                return True
    return False


def phd2_autostart(computer: Computer) -> str:
    """Have PHD2 open with the desktop.

    An entry of yours stays. The one made by hand before is replaced once by
    one that clears what a power cut leaves behind.

    Returns
    -------
    state : `str`
        ``noted``, ``found``, ``filled`` or ``waiting: why``.
    """
    if "phd2_autostart" in computer.noted():
        return "noted"
    if shutil.which("phd2", path=computer.program_path) is None:
        return "waiting: PHD2 is not installed"
    present = computer.autostart.read_text(encoding="utf-8") if computer.autostart.is_file() else None
    if present not in (None, HAND_MADE_AUTOSTART):
        computer.note("phd2_autostart")
        return "found"
    if present is None:
        if _another_starts_phd2(computer):
            computer.note("phd2_autostart")
            return "found"
        # PHD2 must not open before it has something to guide with.
        if "phd2_profile" not in computer.noted():
            return "waiting: the PHD2 profile comes first"
    if not computer.phd2_start.is_file():
        return "waiting: the start program is not there yet"
    entry = f'[Desktop Entry]\nType=Application\nName=PHD2\nExec=sh "{computer.phd2_start}"\n'
    computer.write(computer.autostart, entry)
    computer.note("phd2_autostart")
    return "filled"


def _profile_in_use(computer: Computer) -> str:
    """Name the Ekos profile that KStars uses.

    Returns
    -------
    name : `str`
        Empty when KStars names none.
    """
    return read_groups(read_text(computer.kstars_settings)).get("Ekos", {}).get("profile", "")


def ekos_guider(computer: Computer, database: sqlite3.Connection) -> str:
    """Have the Ekos profile in use guide with PHD2.

    Only a profile that still uses KStars's own guider is changed.

    Returns
    -------
    state : `str`
        ``noted``, ``found``, ``filled`` or ``waiting: why``.
    """
    profile = _profile_in_use(computer)
    if profile in _NO_PROFILE:
        return "waiting: there is no equipment profile in Ekos yet"
    key = f"ekos_guider:{profile}"
    if key in computer.noted():
        return "noted"
    row = database.execute("SELECT id, guidertype FROM profile WHERE name = ?", (profile,)).fetchone()
    if row is None:
        return "waiting: there is no equipment profile in Ekos yet"
    if row[1] not in (None, 0):
        computer.note(key)
        return "found"
    if "phd2_profile" not in computer.noted():
        return "waiting: the PHD2 profile comes first"
    if computer.runs("kstars"):
        return "waiting: KStars is open"
    port = computer.values().get("phd2", {}).get("phd2_port", 4400)
    computer.keep_copy(computer.database)
    with database:
        database.execute(
            "UPDATE profile SET guidertype = 1, guiderhost = 'localhost', guiderport = ? WHERE id = ?",
            (port, row[0]),
        )
    computer.note(key)
    return "filled"


def filter_lock(computer: Computer, database: sqlite3.Connection) -> str:
    """Have Ekos focus through Luminance while a grating is in the light path.

    Returns
    -------
    state : `str`
        ``noted``, ``found``, ``filled`` or ``waiting: why``.
    """
    filters = computer.values().get("filters")
    if not filters:
        return "waiting: the filters are not known yet"
    wheel, luminance = filters["wheel"], filters["luminance"]
    rows = database.execute(
        "SELECT id, Color, LockedFilter FROM filter WHERE Vendor = ?", (wheel,)
    ).fetchall()
    if luminance not in {color for _, color, _ in rows}:
        return "waiting: the filters are not named yet"
    state = "noted"
    for number, color, locked in rows:
        key = f"filter_lock:{wheel}:{color}"
        if color not in filters["gratings"] or key in computer.noted():
            continue
        if locked not in _UNSET:
            state = "found" if state == "noted" else state
        elif computer.runs("kstars"):
            return "waiting: KStars is open"
        else:
            computer.keep_copy(computer.database)
            with database:
                database.execute("UPDATE filter SET LockedFilter = ? WHERE id = ?", (luminance, number))
            state = "filled"
        computer.note(key)
    return state


def _focus_train_settings(database: sqlite3.Connection, profile: str, wheel: str) -> tuple[Any, ...] | None:
    """Find the settings of the optical train that Ekos focuses with.

    Returns
    -------
    row : `tuple` or `None`
        The row's number and its settings; `None` before Ekos saved them, or
        when that train does not have the wheel.
    """
    used = database.execute(
        "SELECT s.settings FROM profilesettings s JOIN profile p ON p.id = s.profile WHERE p.name = ?",
        (profile,),
    ).fetchone()
    if used is None:
        return None
    # "1" is the number under which Ekos keeps the Focus tool.
    train = json.loads(used[0] or "{}").get("1")
    return database.execute(
        "SELECT s.id, s.settings FROM opticaltrainsettings s "
        "JOIN opticaltrains t ON t.id = s.opticaltrain WHERE t.id = ? AND t.filterwheel = ?",
        (train, wheel),
    ).fetchone()


def focus_filter(computer: Computer, database: sqlite3.Connection) -> str:
    """Set Ekos's focus filter to Luminance.

    Ekos starts with the first slot, which may hold the grating, so that
    counts as not set.

    Returns
    -------
    state : `str`
        ``noted``, ``found``, ``filled`` or ``waiting: why``.
    """
    filters = computer.values().get("filters")
    profile = _profile_in_use(computer)
    if not filters or profile in _NO_PROFILE:
        return "waiting: the filters are not known yet"
    key = f"focus_filter:{profile}"
    if key in computer.noted():
        return "noted"
    row = _focus_train_settings(database, profile, filters["wheel"])
    if row is None:
        return "waiting: Ekos has not saved its focus settings yet"
    number, text = row
    settings = json.loads(text or "{}")
    focus = settings.setdefault("1", {})
    unfit = (*_UNSET, *filters["gratings"])
    if focus.get("focusFilter") not in unfit:
        computer.note(key)
        return "found"
    if computer.runs("kstars"):
        return "waiting: KStars is open"
    focus["focusFilter"] = filters["luminance"]
    computer.keep_copy(computer.database)
    with database:
        database.execute(
            "UPDATE opticaltrainsettings SET settings = ? WHERE id = ?",
            (json.dumps(settings, separators=(",", ":")), number),
        )
    kstars = read_text(computer.kstars_settings)
    in_file = read_groups(kstars).get("Focus", {}).get("FocusFilter")
    if in_file is not None and in_file in unfit:
        changed = set_key(kstars, "Focus", "FocusFilter", filters["luminance"])
        computer.write(computer.kstars_settings, changed)
    computer.note(key)
    return "filled"


def _safely(item: Callable[..., str], *arguments: Any) -> str:
    """Do one item, so that a fault in it does not stop the others.

    Returns
    -------
    state : `str`
        As the item gives it, or ``waiting: why``.
    """
    try:
        return item(*arguments)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        return f"waiting: {type(error).__name__}: {error}"


def apply(computer: Computer) -> dict[str, Any]:
    """Fill what is missing and can be filled now.

    Returns
    -------
    result : `dict`
        ``items``: the state of each.
    """
    items = {
        "phd2_profile": _safely(phd2_profile, computer),
        "phd2_autostart": _safely(phd2_autostart, computer),
    }
    kstars_items = {"ekos_guider": ekos_guider, "filter_lock": filter_lock, "focus_filter": focus_filter}
    if not computer.database.is_file():
        items.update(dict.fromkeys(kstars_items, "waiting: KStars has not run yet"))
        return {"items": items}
    database = sqlite3.connect(computer.database, timeout=10)
    try:
        for name, item in kstars_items.items():
            items[name] = _safely(item, computer, database)
    finally:
        database.close()
    return {"items": items}


def status(computer: Computer) -> dict[str, Any]:
    """Say what Ekos holds, and what is noted.

    Returns
    -------
    status : `dict`
        ``trains`` (camera, mount and filter wheel of each optical train of
        the profile in use), ``filters`` (the slot names of each wheel),
        ``values`` (as written by the app) and ``noted``.
    """
    result: dict[str, Any] = {
        "trains": [],
        "filters": {},
        "values": computer.values(),
        "noted": sorted(computer.noted()),
    }
    profile = _profile_in_use(computer)
    if profile in _NO_PROFILE or not computer.database.is_file():
        return result
    database = sqlite3.connect(f"file:{computer.database}?mode=ro", uri=True, timeout=10)
    try:
        rows = database.execute(
            "SELECT t.camera, t.mount, t.filterwheel FROM opticaltrains t "
            "JOIN profile p ON p.id = t.profile WHERE p.name = ? ORDER BY t.id",
            (profile,),
        ).fetchall()
        result["trains"] = [
            {"camera": camera, "mount": mount, "filterwheel": wheel} for camera, mount, wheel in rows
        ]
        for wheel in {wheel for _, _, wheel in rows if wheel not in _UNSET}:
            named = database.execute("SELECT Color FROM filter WHERE Vendor = ? ORDER BY id", (wheel,))
            result["filters"][wheel] = [color for (color,) in named]
    finally:
        database.close()
    return result


def main(arguments: list[str]) -> int:
    """Run one command and print its answer as one line of JSON.

    Returns
    -------
    exit_code : `int`
        0, or 2 for a command that does not exist.
    """
    computer = Computer(os.environ)
    match arguments:
        case ["status"]:
            answer = status(computer)
        case ["apply"]:
            answer = apply(computer)
        case ["note", *items] if items:
            computer.note(*items)
            answer = {"noted": items}
        case _:
            sys.stderr.write("Use: pi_setup.py status | apply | note ITEM...\n")
            return 2
    sys.stdout.write(json.dumps(answer) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
