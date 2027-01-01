"""Purpose: Tests of the script that fills in what a telescope computer lacks.

Description: ``pi_setup.py`` runs as it does on the telescope computer, as a
program of its own, against a home folder of the test's own: PHD2's file, the
desktop's autostart and KStars's database and settings, as on a new computer.
The processes it sees and the system's autostart are folders of the test too.
"""

import ast
import json
import sqlite3
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- runs the script under test
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).parents[1] / "telescope_setup" / "pi_setup.py"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="The script runs on Linux.")

VALUES = {
    "phd2": {
        "name": "Guide scope",
        "camera": "ZWO CCD ASI120MC-S",
        "mount": "Star Adventurer GTi",
        "focal_length_mm": 121,
        "pixel_size_um": 3.75,
        "exposure_ms": 2000,
        "calibration_step_ms": 1800,
        "dec_aggression": 0.65,
        "dec_fast_switch": 0,
        "indi_port": 7624,
        "phd2_port": 4400,
    },
    "filters": {"wheel": "ZWO EFW", "gratings": ["Spectroscopy"], "luminance": "Luminance"},
}

BLANK_PHD2 = """ConfigVersion=2001
LoggingMode=1
currentProfile=1
[profile]
[profile/1]
name=My Equipment
ExposureDurationMs=1000
[profile/1/camera]
LastMenuChoice=None
[profile/1/scope]
LastMenuChoice=None
[graph]
minLength=50
"""
"""PHD2's file after it was first opened and closed."""

KSTARS_SETTINGS = "[Ekos]\nprofile=My Gear\n\n[Focus]\nFocusFilter=Spectroscopy\nFocusExposure=1\n"

HAND_MADE = "[Desktop Entry]\nType=Application\nName=PHD2\nExec=/usr/bin/phd2\n"


class TelescopeComputer:
    """A home folder, as a new telescope computer has it."""

    def __init__(self, folder: Path) -> None:
        """Write the files and the programs."""
        self.home = folder / "home"
        self.root = folder / "root"
        self.proc = folder / "proc"
        programs = folder / "programs"
        for place in (self.home, self.root, self.proc, programs):
            place.mkdir()
        (programs / "phd2").write_text("#!/bin/sh\n", encoding="utf-8")
        (programs / "phd2").chmod(0o755)
        self.environment = {
            "HOME": str(self.home),
            "SETUP_ROOT": str(self.root),
            "SETUP_PROC": str(self.proc),
            "PATH": str(programs),
        }
        self.phd2 = self.home / ".PHDGuidingV2"
        self.autostart = self.home / ".config/autostart/phd2.desktop"
        self.settings = self.home / ".config/kstarsrc"
        self.database = self.home / ".local/share/kstars/userdb.sqlite"
        self.folder = self.home / ".local/share/astrometrics-setup"
        for place in (self.autostart, self.database, self.folder / "values.json"):
            place.parent.mkdir(parents=True, exist_ok=True)
        start = self.home / ".local/bin/astrometrics-phd2"
        start.parent.mkdir(parents=True)
        start.write_text("#!/bin/sh\n", encoding="utf-8")
        self.phd2.write_text(BLANK_PHD2, encoding="utf-8")
        self.settings.write_text(KSTARS_SETTINGS, encoding="utf-8")
        self.give_values(VALUES)
        self._write_database()

    def _write_database(self) -> None:
        """Write KStars's database, with a profile on its own guider."""
        with self.tables() as database:
            database.executescript(
                """
                CREATE TABLE profile (id INTEGER PRIMARY KEY, name TEXT, guidertype INTEGER,
                                      guiderhost TEXT, guiderport INTEGER);
                CREATE TABLE filter (id INTEGER PRIMARY KEY, Vendor TEXT, Color TEXT, LockedFilter TEXT);
                CREATE TABLE opticaltrains (id INTEGER PRIMARY KEY, profile INTEGER, name TEXT, mount TEXT,
                                            camera TEXT, filterwheel TEXT);
                CREATE TABLE opticaltrainsettings (id INTEGER PRIMARY KEY, opticaltrain INTEGER,
                                                   settings TEXT);
                CREATE TABLE profilesettings (id INTEGER PRIMARY KEY, profile INTEGER, settings TEXT);
                INSERT INTO profile VALUES (1, 'Simulators', 0, NULL, NULL), (2, 'My Gear', 0, NULL, NULL);
                INSERT INTO filter VALUES (1, 'ZWO EFW', 'Spectroscopy', '--'),
                    (2, 'ZWO EFW', 'Luminance', '--'), (3, 'ZWO EFW', 'None', '--');
                INSERT INTO opticaltrains VALUES
                    (3, 2, 'Primary', 'Star Adventurer GTi', 'ZWO CCD ASI533MM Pro', 'ZWO EFW'),
                    (4, 2, 'Secondary', 'Star Adventurer GTi', 'ZWO CCD ASI120MC-S', '--');
                INSERT INTO opticaltrainsettings VALUES
                    (3, 3, '{"0":{"captureExposureN":60},"1":{"focusFilter":"Spectroscopy"}}'),
                    (4, 4, '{"4":{}}');
                -- The train each tool uses: the Focus tool ("1") the main one.
                INSERT INTO profilesettings VALUES (1, 2, '{"0":3,"1":3,"4":4}');
                """
            )

    @contextmanager
    def tables(self) -> Generator[sqlite3.Connection]:
        """Open KStars's database, keep the changes and close it.

        Yields
        ------
        database : `sqlite3.Connection`
            The database.
        """
        database = sqlite3.connect(self.database)
        try:
            with database:
                yield database
        finally:
            database.close()

    def give_values(self, values: dict[str, Any]) -> None:
        """Write the values as the app does."""
        (self.folder / "values.json").write_text(json.dumps(values), encoding="utf-8")

    def open_program(self, number: int, name: str) -> None:
        """Show a program as running."""
        (self.proc / str(number)).mkdir()
        (self.proc / str(number) / "comm").write_text(f"{name}\n", encoding="utf-8")

    def close_programs(self) -> None:
        """Show nothing as running."""
        for entry in self.proc.glob("*/comm"):
            entry.write_text("sh\n", encoding="utf-8")

    def run(self, *words: str) -> dict[str, Any]:
        """Run the script as the app does.

        Returns
        -------
        answer : `dict`
            What it printed.
        """
        done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            [sys.executable, "-I", str(SCRIPT), *words],
            env=self.environment, capture_output=True, text=True, timeout=60, check=True,
        )  # fmt: skip
        return json.loads(done.stdout)

    def apply(self) -> dict[str, str]:
        """Fill in what is missing.

        Returns
        -------
        items : `dict` [`str`, `str`]
            The state of each.
        """
        return self.run("apply")["items"]

    def rows(self, query: str) -> list[tuple[Any, ...]]:
        """Read from the database.

        Returns
        -------
        rows : `list` [`tuple`]
            The rows.
        """
        with self.tables() as database:
            return database.execute(query).fetchall()

    def focus_filter(self) -> str:
        """Give the focus filter of the main train.

        Returns
        -------
        name : `str`
            As Ekos keeps it.
        """
        [(text,)] = self.rows("SELECT settings FROM opticaltrainsettings WHERE opticaltrain = 3")
        return json.loads(text)["1"]["focusFilter"]


@pytest.fixture
def computer(tmp_path: Path) -> TelescopeComputer:
    """Give a new telescope computer.

    Returns
    -------
    computer : `TelescopeComputer`
        The stand-in.
    """
    return TelescopeComputer(tmp_path)


def test_a_new_computer_is_filled_in(computer: TelescopeComputer) -> None:
    """Each item is filled, with a copy of each file as it was."""
    items = computer.apply()

    assert set(items.values()) == {"filled"}
    phd2 = computer.phd2.read_text(encoding="utf-8")
    assert "currentProfile=2\nServerMode=1" in phd2
    assert "[profile/2/indi]\nINDIhost=localhost\nINDIport=7624\nINDIcam=ZWO CCD ASI120MC-S" in phd2
    assert "[profile/2/scope/GuideAlgorithm/Y/ResistSwitch]\naggression=0.65\nfastSwitch=0" in phd2
    assert "[profile/1]\nname=My Equipment" in phd2
    assert f'Exec=sh "{computer.home}/.local/bin/astrometrics-phd2"' in computer.autostart.read_text(
        encoding="utf-8"
    )
    assert computer.rows("SELECT guidertype, guiderhost, guiderport FROM profile") == [
        (0, None, None),
        (1, "localhost", 4400),
    ]
    assert computer.rows("SELECT Color, LockedFilter FROM filter")[0] == ("Spectroscopy", "Luminance")
    assert computer.focus_filter() == "Luminance"
    assert "FocusFilter=Luminance\nFocusExposure=1" in computer.settings.read_text(encoding="utf-8")
    copy = computer.phd2.with_name(".PHDGuidingV2.before-astrometrics")
    assert copy.read_text(encoding="utf-8") == BLANK_PHD2
    assert computer.database.with_name("userdb.sqlite.before-astrometrics").is_file()
    assert computer.settings.with_name("kstarsrc.before-astrometrics").is_file()


def test_what_you_change_or_remove_later_stays_so(computer: TelescopeComputer) -> None:
    """Every filled item is noted."""
    computer.apply()
    computer.autostart.unlink()
    computer.phd2.write_text(BLANK_PHD2, encoding="utf-8")
    with computer.tables() as database:
        database.execute("UPDATE profile SET guidertype = 0 WHERE id = 2")
        database.execute("UPDATE filter SET LockedFilter = '--'")

    items = computer.apply()

    assert set(items.values()) == {"noted"}
    assert not computer.autostart.exists()
    assert computer.phd2.read_text(encoding="utf-8") == BLANK_PHD2
    assert computer.rows("SELECT guidertype FROM profile WHERE id = 2") == [(0,)]
    assert computer.rows("SELECT LockedFilter FROM filter WHERE id = 1") == [("--",)]


def test_an_open_program_keeps_its_files(computer: TelescopeComputer) -> None:
    """What had to wait is filled once it is closed."""
    computer.open_program(100, "kstars")
    computer.open_program(101, "phd2")
    database = computer.database.read_bytes()

    items = computer.apply()

    assert all(state.startswith("waiting") for state in items.values()), items
    assert computer.phd2.read_text(encoding="utf-8") == BLANK_PHD2
    assert computer.database.read_bytes() == database
    assert not computer.autostart.exists()

    computer.close_programs()
    assert set(computer.apply().values()) == {"filled"}


def test_what_is_already_set_is_only_noted(computer: TelescopeComputer) -> None:
    """A computer set up by hand is left as it is."""
    computer.phd2.write_text(
        BLANK_PHD2 + "[profile/2/camera]\nLastMenuChoice=INDI Camera [ZWO CCD ASI120MC-S]\n"
        "[profile/2/indi]\nINDIcam=ZWO CCD ASI120MC-S\n",
        encoding="utf-8",
    )
    computer.autostart.write_text("[Desktop Entry]\nExec=/usr/bin/phd2 --instance 1\n", encoding="utf-8")
    computer.settings.write_text(
        "[Ekos]\nprofile=My Gear\n[Focus]\nFocusFilter=Luminance\n", encoding="utf-8"
    )
    with computer.tables() as database:
        database.execute("UPDATE profile SET guidertype = 1 WHERE id = 2")
        database.execute("UPDATE filter SET LockedFilter = 'Luminance' WHERE id = 1")
        luminance = '{"1":{"focusFilter":"Luminance"}}'
        database.execute("UPDATE opticaltrainsettings SET settings = ? WHERE id = 3", (luminance,))
    files = (computer.phd2, computer.autostart, computer.settings, computer.database)
    before = [path.read_bytes() for path in files]

    items = computer.apply()

    assert set(items.values()) == {"found"}, items
    assert [path.read_bytes() for path in files] == before
    assert set(computer.apply().values()) == {"noted"}


def test_the_hand_made_autostart_entry_is_replaced_once(computer: TelescopeComputer) -> None:
    """It did not clear what a power cut leaves behind."""
    computer.autostart.write_text(HAND_MADE, encoding="utf-8")

    assert computer.apply()["phd2_autostart"] == "filled"
    assert "astrometrics-phd2" in computer.autostart.read_text(encoding="utf-8")
    copy = computer.autostart.with_name("phd2.desktop.before-astrometrics")
    assert copy.read_text(encoding="utf-8") == HAND_MADE

    computer.autostart.write_text(HAND_MADE, encoding="utf-8")
    assert computer.apply()["phd2_autostart"] == "noted"
    assert computer.autostart.read_text(encoding="utf-8") == HAND_MADE


def test_another_entry_that_starts_phd2_is_enough(computer: TelescopeComputer) -> None:
    """Else PHD2 would open twice."""
    system = computer.root / "etc/xdg/autostart"
    system.mkdir(parents=True)
    (system / "guider.desktop").write_text("[Desktop Entry]\nExec=phd2\n", encoding="utf-8")

    assert computer.apply()["phd2_autostart"] == "found"
    assert not computer.autostart.exists()


def test_only_the_train_that_focuses_gets_the_focus_filter(computer: TelescopeComputer) -> None:
    """The guide train keeps its settings, also with the same wheel."""
    with computer.tables() as database:
        database.execute("UPDATE opticaltrains SET filterwheel = 'ZWO EFW' WHERE id = 4")

    assert computer.apply()["focus_filter"] == "filled"

    assert computer.rows("SELECT settings FROM opticaltrainsettings WHERE opticaltrain = 4") == [
        ('{"4":{}}',)
    ]


def test_a_phd2_profile_in_use_stays_in_use(computer: TelescopeComputer) -> None:
    """The new one is added beside it, and a turned-off server stays off."""
    computer.phd2.write_text(
        "currentProfile=1\nServerMode=0\n[profile/1]\nname=Guide scope\n"
        "[profile/1/camera]\nLastMenuChoice=ZWO ASI Camera\n",
        encoding="utf-8",
    )

    assert computer.apply()["phd2_profile"] == "filled"

    text = computer.phd2.read_text(encoding="utf-8")
    assert "currentProfile=1\nServerMode=0\n" in text
    assert "ServerMode=1" not in text
    assert "[profile/2]\nname=Guide scope (Astrometrics)" in text


def test_nothing_is_filled_before_the_app_knows_the_values(computer: TelescopeComputer) -> None:
    """Nor before KStars made its database."""
    computer.give_values({})
    assert all(state.startswith("waiting") for state in computer.apply().values())
    assert computer.phd2.read_text(encoding="utf-8") == BLANK_PHD2

    computer.give_values(VALUES)
    computer.database.unlink()
    items = computer.apply()
    assert items["filter_lock"] == "waiting: KStars has not run yet"


def test_a_profile_without_its_filters_named_waits(computer: TelescopeComputer) -> None:
    """A new wheel names its slots "Filter 1" and so on."""
    with computer.tables() as database:
        database.execute("UPDATE filter SET Color = 'Filter ' || id")

    assert computer.apply()["filter_lock"] == "waiting: the filters are not named yet"


def test_it_says_what_ekos_holds(computer: TelescopeComputer) -> None:
    """The slot names come in the wheel's order."""
    computer.run("note", "gps_driver", "clock_chrony")

    status = computer.run("status")

    assert status["trains"] == [
        {"camera": "ZWO CCD ASI533MM Pro", "mount": "Star Adventurer GTi", "filterwheel": "ZWO EFW"},
        {"camera": "ZWO CCD ASI120MC-S", "mount": "Star Adventurer GTi", "filterwheel": "--"},
    ]
    assert status["filters"] == {"ZWO EFW": ["Spectroscopy", "Luminance", "None"]}
    assert status["values"] == VALUES
    assert status["noted"] == ["clock_chrony", "gps_driver"]


def test_it_runs_on_the_python_of_the_telescope_computer() -> None:
    """Debian 12 has Python 3.11, so no newer grammar is used."""
    ast.parse(SCRIPT.read_text(encoding="utf-8"), feature_version=(3, 11))
