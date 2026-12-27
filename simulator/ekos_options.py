"""Purpose: Write the settings of the KStars that the simulator starts.

Description: `write_setup` writes KStars's two files before it starts
(`simulator.kstars_launch`): the settings file ``kstarsrc``, and the database
``userdb.sqlite`` with the equipment. KStars must be closed, because it writes
both itself.

* **One profile**, `PROFILE_NAME`: the simulated devices on the ports of this
  start, and the real PHD2 as the guider.
* **Two optical trains.** An *optical train* is a telescope with the devices
  on it. One has the main camera, the other the guide camera.
* **The options of the real telescope** (`simulator.recorded_telescope`), so
  that Ekos refocuses, waits for the guiding and dithers as there.
* The simulator's site, and no first-start questions or notifications.

`wrong_ports` reads the ports back. They decide which telescope KStars
commands, so KStars starts only when they are this simulator's.
"""

import configparser
import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from simulator.device_settings import FILTER_WHEEL_SLOTS
from simulator.recorded_telescope import EKOS_OPTIONS, EMPTY_SLOT_NAME, FILTER_WHEEL_NAMES

__all__ = [
    "DATABASE_FILE",
    "PROFILE_NAME",
    "SETTINGS_FILE",
    "EkosSetup",
    "write_first_settings",
    "write_setup",
    "wrong_ports",
]

PROFILE_NAME = "Astrometrics Simulator"
CAMERA = "CCD Simulator"
GUIDE_CAMERA = "Guide Simulator"
FOCUSER = "Focuser Simulator"
WHEEL = "Filter Simulator"
HOST = "localhost"
#: The number of an outside PHD2 among Ekos's guiders.
PHD2_GUIDER = 1
#: The number under which an optical train keeps the settings of each tool.
TOOL_NUMBERS = {"Capture": "0", "Focus": "1", "Mount": "2", "Align": "3", "Guide": "4"}
#: The files, below the folder of the Flatpak.
SETTINGS_FILE = Path("config") / "kstarsrc"
DATABASE_FILE = Path("data") / "kstars" / "userdb.sqlite"
NOTIFICATIONS_FILE = Path("config") / "kstars.notifyrc"
INDEX_FOLDER = Path("data") / "kstars" / "astrometry"
"""Holds the star indexes that Ekos solves pictures with."""

#: No questions at the first start.
FIRST_SETTINGS: dict[str, dict[str, Any]] = {
    "GUI": {"RunStartupWizard": False},
    "General": {"KStarsFirstRun": False},
}

#: What is not an option of the real telescope but keeps a night going here.
OWN_SETTINGS: dict[str, dict[str, Any]] = {
    **FIRST_SETTINGS,
    # Saved driver files, time and site would overwrite the simulators' own.
    "Ekos": {"neverLoadConfig": True, "loadConfigOnConnection": False, "profile": PROFILE_NAME},
    "indi": {"useTimeUpdate": False, "useGeographicUpdate": False},
    "Align": {
        "AlignBinning": "1x1",
        "AlignUseCurrentFilter": False,
        "AlignDarkFrame": False,
        "AstrometryUseRotator": False,
        "AstrometryAutoUpdateImageScale": True,
        "AstrometryUseImageScale": True,
    },
    "Scheduler": {
        "ResetGuideCalibration": False,
        "ReuseGuideCalibration": True,
        "RememberJobProgress": True,
    },
    # PHD2's first calibration takes longer than the 300 s Ekos allows: 314 s
    # were measured on 24 December 2026.
    "Capture": {"CaptureOperationsTimeout": 900},
}


@dataclass(frozen=True)
class EkosSetup:
    """What a start tells KStars about its telescope.

    Attributes
    ----------
    indi_port, phd2_port : `int`
        The ports of this simulator.
    mount : `str`
        The INDI name of the mount.
    latitude, longitude, elevation : `float`
        The simulator's site, in degrees and meters.
    focal_length_mm, aperture_mm : `float`
        The main telescope.
    guide_focal_length_mm, guide_aperture_mm : `float`
        The guide telescope.
    """

    indi_port: int
    phd2_port: int
    mount: str
    latitude: float
    longitude: float
    elevation: float
    focal_length_mm: float
    aperture_mm: float
    guide_focal_length_mm: float
    guide_aperture_mm: float


def _read_settings(path: Path) -> configparser.RawConfigParser:
    """Read the settings file; an absent one is empty.

    Returns
    -------
    settings : `configparser.RawConfigParser`
        Its groups.
    """
    settings = configparser.RawConfigParser(strict=False, delimiters=("=",))
    settings.optionxform = str  # KStars's names have capital letters
    settings.read(path, encoding="utf-8")
    return settings


def _write_settings(folder: Path, *groups: Mapping[str, Mapping[str, Any]]) -> None:
    """Set values in the settings file, and leave the others."""
    path = folder / SETTINGS_FILE
    settings = _read_settings(path)
    for group in groups:
        for name, values in group.items():
            if not settings.has_section(name):
                settings.add_section(name)
            for key, value in values.items():
                settings.set(name, key, str(value).lower() if isinstance(value, bool) else str(value))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        settings.write(handle, space_around_delimiters=False)


def write_first_settings(folder: Path) -> None:
    """Write what a KStars needs that was never open, so that it asks nothing.

    Parameters
    ----------
    folder : `pathlib.Path`
        The folder of the Flatpak KStars.
    """
    _write_settings(folder, FIRST_SETTINGS)


def _set_row(
    database: sqlite3.Connection, table: str, key: Mapping[str, Any], values: Mapping[str, Any]
) -> int:
    """Change the row with a key, or add it.

    Returns
    -------
    number : `int`
        The row's ``id``, which other tables name.
    """
    where = " AND ".join(f"{name} = ?" for name in key)
    row = database.execute(
        f"SELECT id FROM {table} WHERE {where} ORDER BY id", tuple(key.values())
    ).fetchone()
    if row is None:
        columns = {**key, **values}
        marks = ", ".join("?" * len(columns))
        cursor = database.execute(
            f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({marks})", tuple(columns.values())
        )
        return int(cursor.lastrowid or 0)
    if values:
        changes = ", ".join(f"{name} = ?" for name in values)
        database.execute(f"UPDATE {table} SET {changes} WHERE id = ?", (*values.values(), row[0]))
    return int(row[0])


def _telescope(database: sqlite3.Connection, model: str, focal_length_mm: float, aperture_mm: float) -> str:
    """Add a telescope to the equipment.

    Returns
    -------
    name : `str`
        The name that an optical train gives it.
    """
    vendor = "Simulated"
    _set_row(
        database,
        "telescope",
        {"Vendor": vendor, "Model": model},
        {"Type": "Refractor", "FocalLength": focal_length_mm, "Aperture": aperture_mm},
    )
    return f"{vendor} {model} {focal_length_mm:.0f}@F/{focal_length_mm / aperture_mm:.1f}"


def _write_train_options(database: sqlite3.Connection, train: int, options: Mapping[str, Any]) -> None:
    """Set the options that KStars keeps for one optical train."""
    row = database.execute(
        "SELECT settings FROM opticaltrainsettings WHERE opticaltrain = ?", (train,)
    ).fetchone()
    settings = json.loads(row[0]) if row and row[0] else {}
    for tool, values in options.items():
        settings.setdefault(TOOL_NUMBERS[tool], {}).update(values)
    _set_row(database, "opticaltrainsettings", {"opticaltrain": train}, {"settings": json.dumps(settings)})


def _write_filters(database: sqlite3.Connection) -> None:
    """Name the wheel's slots, and what each filter focuses in.

    The real telescope focuses in Luminance also for Spectroscopy, because
    spectra are no stars that can be measured. KStars keeps a row for each
    slot, in their order. With another number of rows it writes them all anew,
    without the locks.
    """
    names = [name for name, _short in FILTER_WHEEL_NAMES]
    names += [EMPTY_SLOT_NAME] * (FILTER_WHEEL_SLOTS - len(names))
    rows = [(WHEEL, name, "Luminance" if name == "Spectroscopy" else "--") for name in names]
    database.execute("DELETE FROM filter WHERE Vendor = ?", (WHEEL,))
    database.executemany(
        "INSERT INTO filter (Vendor, Model, Type, Color, LockedFilter) VALUES (?, '', '', ?, ?)", rows
    )


def _write_equipment(database: sqlite3.Connection, setup: EkosSetup) -> None:
    """Write the profile, its drivers, the telescopes and the trains."""
    profile = _set_row(
        database,
        "profile",
        {"name": PROFILE_NAME},
        {
            "host": HOST,
            "port": setup.indi_port,
            # Below zero: no INDI web manager.
            "indiwebmanagerport": -1,
            # A profile that connects its devices when Ekos starts.
            "autoconnect": 1,
            "guidertype": PHD2_GUIDER,
            "guiderhost": HOST,
            "guiderport": setup.phd2_port,
            "indihub": 0,
            "portselector": 0,
            "remotedrivers": "",
            "scripts": "",
            "driversource": "system",
        },
    )
    database.execute("DELETE FROM driver WHERE profile = ?", (profile,))
    database.executemany(
        "INSERT INTO driver (label, role, profile) VALUES (?, ?, ?)",
        [
            (label, role, profile)
            for label, role in (
                (setup.mount, "Telescopes"),
                (CAMERA, "CCDs"),
                (GUIDE_CAMERA, "CCDs"),
                (WHEEL, "Filter Wheels"),
                (FOCUSER, "Focusers"),
            )
        ],
    )
    main = _telescope(database, "Main", setup.focal_length_mm, setup.aperture_mm)
    guide = _telescope(database, "Guide", setup.guide_focal_length_mm, setup.guide_aperture_mm)
    trains = [
        _set_row(
            database,
            "opticaltrains",
            {"profile": profile, "name": name},
            {
                "mount": setup.mount,
                "dustcap": "--",
                "lightbox": "--",
                "scope": scope,
                "reducer": 1.0,
                "rotator": "--",
                "focuser": FOCUSER,
                "filterwheel": WHEEL,
                "camera": camera,
                "guider": GUIDE_CAMERA,
            },
        )
        for name, scope, camera in (("Primary", main, CAMERA), ("Secondary", guide, GUIDE_CAMERA))
    ]
    first, second = trains
    # Which train each tool uses. The guider looks through the guide telescope.
    tools = {str(number): second if number == int(TOOL_NUMBERS["Guide"]) else first for number in range(7)}
    _set_row(database, "profilesettings", {"profile": profile}, {"settings": json.dumps(tools)})
    _write_train_options(
        database, first, {tool: EKOS_OPTIONS[tool] for tool in ("Capture", "Focus", "Mount", "Align")}
    )
    # With the whole picture, Ekos would send PHD2 a star position of its own.
    _write_train_options(database, second, {"Guide": {"guideSubframe": True}})


def write_setup(folder: Path, setup: EkosSetup, events: Path | None = None) -> None:
    """Write both files. Call it while KStars is closed.

    Parameters
    ----------
    folder : `pathlib.Path`
        The folder of the Flatpak KStars. Its database must be there.
    setup : `EkosSetup`
        This start's telescope.
    events : `pathlib.Path`, optional
        KStars's own list of notifications. All of them are silenced.
    """
    database = sqlite3.connect(folder / DATABASE_FILE)
    try:
        with database:
            _write_equipment(database, setup)
            _write_filters(database)
    finally:
        database.close()
    _write_settings(
        folder,
        OWN_SETTINGS,
        EKOS_OPTIONS["file"],
        {
            "Location": {
                "CityName": PROFILE_NAME,
                "ProvinceName": "",
                "CountryName": "",
                "Latitude": setup.latitude,
                "Longitude": setup.longitude,
                "Elevation": setup.elevation,
                "TimeZone": round(setup.longitude / 15.0),
                "DST": "--",
            },
            "Guide": {
                "GuiderType": PHD2_GUIDER,
                "GuideSubframe": True,
                "PHD2Host": HOST,
                "PHD2Port": setup.phd2_port,
            },
            "StellarSolver": {"AstrometryIndexFolderList": folder / INDEX_FOLDER},
        },
    )
    if events is not None and events.is_file():
        names = [
            line for line in events.read_text(encoding="utf-8").splitlines() if line.startswith("[Event/")
        ]
        silent = "".join(f"{name}\nAction=\nSound=\n\n" for name in names)
        (folder / NOTIFICATIONS_FILE).write_text(silent, encoding="utf-8")


def wrong_ports(folder: Path, allowed: set[int]) -> list[str]:
    """Read back which ports KStars will use, and list those not allowed.

    Parameters
    ----------
    folder : `pathlib.Path`
        The folder of the Flatpak KStars.
    allowed : `set` [`int`]
        The ports that this simulator opened.

    Returns
    -------
    wrong : `list` [`str`]
        One text for each fault. KStars may start only when it is empty.
    """
    settings = _read_settings(folder / SETTINGS_FILE)
    wrong = []
    if settings.get("Ekos", "profile", fallback="") != PROFILE_NAME:
        wrong.append("another profile is chosen")
    database = sqlite3.connect(f"file:{folder / DATABASE_FILE}?mode=ro", uri=True)
    try:
        rows = database.execute(
            "SELECT host, port, indiwebmanagerport, guiderhost, guiderport, remotedrivers "
            "FROM profile WHERE name = ?",
            (PROFILE_NAME,),
        ).fetchall()
    finally:
        database.close()
    if len(rows) != 1:
        return [*wrong, f"{len(rows)} profiles have its name"]
    host, port, web_port, guider_host, guider_port, remote_drivers = rows[0]
    ends = {
        "INDI": (host, port),
        "PHD2": (guider_host, guider_port),
        "PHD2 in the settings": (
            settings.get("Guide", "PHD2Host", fallback=""),
            settings.getint("Guide", "PHD2Port", fallback=0),
        ),
    }
    wrong += [
        f"{name}: {place}:{number}"
        for name, (place, number) in ends.items()
        if place != HOST or number not in allowed
    ]
    if (web_port or 0) > 0 or remote_drivers:
        wrong.append("it names other INDI servers")
    return wrong
