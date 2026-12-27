"""Purpose: Test the settings written for the simulator's KStars."""

import configparser
import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from simulator import ekos_options
from simulator.ekos_options import PROFILE_NAME, EkosSetup
from simulator.recorded_telescope import EKOS_OPTIONS

SETUP = EkosSetup(
    indi_port=5001,
    phd2_port=5002,
    mount="Telescope Simulator",
    latitude=48.0,
    longitude=11.0,
    elevation=500.0,
    focal_length_mm=405.0,
    aperture_mm=75.0,
    guide_focal_length_mm=121.05,
    guide_aperture_mm=32.0,
)

#: The tables as KStars 3.8.6 makes them, without the columns not used here.
TABLES = """
CREATE TABLE profile (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, host TEXT, port INTEGER,
  indiwebmanagerport INTEGER, autoconnect INTEGER DEFAULT 1, guidertype INTEGER DEFAULT 0, guiderhost TEXT,
  guiderport INTEGER, indihub INTEGER DEFAULT 0, portselector INTEGER DEFAULT 1, remotedrivers TEXT,
  scripts TEXT, driversource TEXT DEFAULT 'system');
CREATE TABLE driver (id INTEGER PRIMARY KEY AUTOINCREMENT, label TEXT NOT NULL, role TEXT NOT NULL,
  profile INTEGER NOT NULL);
CREATE TABLE opticaltrains (id INTEGER PRIMARY KEY AUTOINCREMENT, profile INTEGER, name TEXT, mount TEXT,
  dustcap TEXT, lightbox TEXT, scope TEXT, reducer REAL, rotator TEXT, focuser TEXT, filterwheel TEXT,
  camera TEXT, guider TEXT);
CREATE TABLE opticaltrainsettings (id INTEGER PRIMARY KEY AUTOINCREMENT, opticaltrain INTEGER, settings TEXT);
CREATE TABLE profilesettings (id INTEGER PRIMARY KEY AUTOINCREMENT, profile INTEGER, settings TEXT);
CREATE TABLE telescope (id INTEGER PRIMARY KEY AUTOINCREMENT, Vendor TEXT, Aperture REAL, Model TEXT,
  Type TEXT, FocalLength REAL);
CREATE TABLE filter (id INTEGER PRIMARY KEY AUTOINCREMENT, Vendor TEXT, Model TEXT, Type TEXT, Color TEXT,
  LockedFilter TEXT DEFAULT '--');
INSERT INTO profile (name, host, port) VALUES ('Mine', 'localhost', 7624);
INSERT INTO driver (label, role, profile) VALUES ('My Mount', 'Telescopes', 1);
INSERT INTO filter (Vendor, Color) VALUES ('Filter Simulator', 'Red'), ('My Wheel', 'Blue');
"""


@pytest.fixture
def kstars(tmp_path: Path) -> Path:
    """Make the files of a KStars that also has other equipment.

    Returns
    -------
    folder : `pathlib.Path`
        Its folder.
    """
    for name in (ekos_options.SETTINGS_FILE, ekos_options.DATABASE_FILE):
        (tmp_path / name).parent.mkdir(parents=True)
    (tmp_path / ekos_options.SETTINGS_FILE).write_text(
        "[Guide]\nPHD2Port=4401\n\n[Colors]\nSkyColor=#000000\n", encoding="utf-8"
    )
    database = sqlite3.connect(tmp_path / ekos_options.DATABASE_FILE)
    database.executescript(TABLES)
    database.close()
    return tmp_path


def read(folder: Path, query: str) -> list[tuple]:
    """Read rows of the database.

    Returns
    -------
    rows : `list` [`tuple`]
        The rows.
    """
    database = sqlite3.connect(folder / ekos_options.DATABASE_FILE)
    rows = database.execute(query).fetchall()
    database.close()
    return rows


def settings_of(folder: Path) -> configparser.RawConfigParser:
    """Read the settings file.

    Returns
    -------
    settings : `configparser.RawConfigParser`
        Its groups.
    """
    settings = configparser.RawConfigParser(delimiters=("=",))
    settings.optionxform = str
    settings.read(folder / ekos_options.SETTINGS_FILE, encoding="utf-8")
    return settings


def test_the_profile_names_the_devices_and_ports_of_this_start(kstars: Path) -> None:
    """Other equipment stays, and the next start changes the same rows."""
    ekos_options.write_setup(kstars, SETUP)
    ekos_options.write_setup(kstars, replace(SETUP, indi_port=6001, mount="Star Adventurer GTi"))

    assert read(kstars, "SELECT name, port, guidertype, guiderport FROM profile") == [
        ("Mine", 7624, 0, None),
        (PROFILE_NAME, 6001, 1, 5002),
    ]
    assert read(kstars, "SELECT label FROM driver WHERE profile = 1") == [("My Mount",)]
    assert len(read(kstars, "SELECT * FROM driver WHERE profile = 2")) == 5
    trains = read(kstars, "SELECT name, mount, scope, camera, guider FROM opticaltrains")
    assert trains == [
        ("Primary", "Star Adventurer GTi", "Simulated Main 405@F/5.4", "CCD Simulator", "Guide Simulator"),
        (
            "Secondary",
            "Star Adventurer GTi",
            "Simulated Guide 121@F/3.8",
            "Guide Simulator",
            "Guide Simulator",
        ),
    ]
    ((tools,),) = read(kstars, "SELECT settings FROM profilesettings")
    assert json.loads(tools) == {"0": 1, "1": 1, "2": 1, "3": 1, "4": 2, "5": 1, "6": 1}


def test_ekos_gets_the_real_telescopes_options(kstars: Path) -> None:
    """In the train, where Ekos looks first, and in the settings file."""
    ekos_options.write_setup(kstars, SETUP)

    ((main,), (guide,)) = read(kstars, "SELECT settings FROM opticaltrainsettings ORDER BY opticaltrain")
    assert json.loads(main)["1"] == EKOS_OPTIONS["Focus"]
    assert json.loads(guide) == {"4": {"guideSubframe": True}}
    settings = settings_of(kstars)
    assert settings.get("Guide", "DitherPixels") == "1.5"
    assert settings.get("Guide", "PHD2Port") == "5002"
    assert settings.get("Colors", "SkyColor") == "#000000"
    assert settings.get("Location", "Latitude") == "48.0"
    assert settings.get("Location", "TimeZone") == "1"
    assert settings.get("GUI", "RunStartupWizard") == "false"


def test_the_wheel_has_a_row_for_each_slot(kstars: Path) -> None:
    """KStars drops every lock when the rows do not match the slots."""
    for _ in range(2):
        ekos_options.write_setup(kstars, SETUP)
        rows = read(kstars, "SELECT Color, LockedFilter FROM filter WHERE Vendor = 'Filter Simulator'")
        assert rows == [("Spectroscopy", "Luminance"), ("Luminance", "--"), *[("None", "--")] * 6]
    assert read(kstars, "SELECT Color FROM filter WHERE Vendor = 'My Wheel'") == [("Blue",)]


def test_ports_of_another_telescope_are_found(kstars: Path) -> None:
    """KStars must never command a telescope that this start did not open."""
    ekos_options.write_setup(kstars, SETUP)
    assert ekos_options.wrong_ports(kstars, {5001, 5002}) == []
    assert len(ekos_options.wrong_ports(kstars, {5002})) == 1
    assert len(ekos_options.wrong_ports(kstars, {5001})) == 2

    database = sqlite3.connect(kstars / ekos_options.DATABASE_FILE)
    with database:
        database.execute("UPDATE profile SET host = '192.168.1.5' WHERE name = ?", (PROFILE_NAME,))
    database.close()
    assert ekos_options.wrong_ports(kstars, {5001, 5002}) == ["INDI: 192.168.1.5:5001"]


def test_another_chosen_profile_is_found(kstars: Path) -> None:
    """Ekos opens the profile that the settings file names."""
    ekos_options.write_setup(kstars, SETUP)
    path = kstars / ekos_options.SETTINGS_FILE
    path.write_text(path.read_text(encoding="utf-8").replace(f"profile={PROFILE_NAME}", "profile=Mine"))

    assert ekos_options.wrong_ports(kstars, {5001, 5002}) == ["another profile is chosen"]


def test_every_notification_is_silenced(kstars: Path, tmp_path: Path) -> None:
    """KStars would show them on the user's desktop."""
    events = tmp_path / "events"
    events.write_text("[Global]\nName=KStars\n[Event/One]\nAction=Popup\n[Event/Two]\nSound=a.ogg\n")

    ekos_options.write_setup(kstars, SETUP, events)

    written = (kstars / ekos_options.NOTIFICATIONS_FILE).read_text(encoding="utf-8")
    assert written == "[Event/One]\nAction=\nSound=\n\n[Event/Two]\nAction=\nSound=\n\n"
