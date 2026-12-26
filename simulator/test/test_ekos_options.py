"""Purpose: Test writing the recorded options into a made-up KStars folder."""

import json
import sqlite3
from pathlib import Path

import pytest

from simulator import ekos_options
from simulator.recorded_telescope import EKOS_OPTIONS


@pytest.fixture
def kstars(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Make the two files of a KStars with a simulated and another camera.

    Returns
    -------
    folder : `pathlib.Path`
        Its folder.
    """
    monkeypatch.setattr(ekos_options, "kstars_is_open", lambda: False)
    folder = tmp_path / "kstars"
    for name in (ekos_options.SETTINGS_FILE, ekos_options.DATABASE_FILE):
        (folder / name).parent.mkdir(parents=True)
    (folder / ekos_options.SETTINGS_FILE).write_text(
        "[Guide]\nPHD2Port=4401\nDitherPixels=3\n\n[Location]\nCityName=Test Town\n", encoding="utf-8"
    )
    database = sqlite3.connect(folder / ekos_options.DATABASE_FILE)
    database.execute(
        "CREATE TABLE opticaltrains "
        "(id INTEGER, profile INTEGER, name TEXT, camera TEXT, mount TEXT, guider TEXT)"
    )
    database.execute("CREATE TABLE opticaltrainsettings (id INTEGER, opticaltrain INTEGER, settings TEXT)")
    kept = json.dumps({"0": {"guideDeviation": 2, "other": 7}})
    database.executemany(
        "INSERT INTO opticaltrains VALUES (?, ?, ?, ?, ?, ?)",
        [
            (1, 3, "Primary", "CCD Simulator", "Telescope Simulator", "Guide Simulator"),
            (2, 1, "Mine", "ZWO", "Telescope Simulator", "Telescope Simulator"),
        ],
    )
    database.execute("CREATE TABLE driver (label TEXT, profile INTEGER)")
    database.executemany(
        "INSERT INTO driver VALUES (?, ?)", [("Telescope Simulator", 3), ("Telescope Simulator", 1)]
    )
    database.execute(
        "CREATE TABLE filter (id INTEGER PRIMARY KEY, Vendor TEXT, Model TEXT, Type TEXT, Color TEXT, "
        "LockedFilter TEXT DEFAULT '--')"
    )
    database.executemany("INSERT INTO opticaltrainsettings VALUES (?, ?, ?)", [(1, 1, kept), (2, 2, kept)])
    database.commit()
    database.close()
    return folder


def _train_settings(folder: Path) -> list[dict]:
    """Read the settings of both trains.

    Returns
    -------
    settings : `list` [`dict`]
        In the order of the trains.
    """
    database = sqlite3.connect(folder / ekos_options.DATABASE_FILE)
    rows = database.execute("SELECT settings FROM opticaltrainsettings ORDER BY id").fetchall()
    database.close()
    return [json.loads(text) for (text,) in rows]


def test_only_the_simulators_equipment_gets_the_options(kstars: Path, tmp_path: Path) -> None:
    """Other equipment and other options stay, and a second run adds none."""
    arguments = ["--kstars", str(kstars), "--backups", str(tmp_path / "saved")]

    assert ekos_options.main(arguments) == 0

    simulated, other = _train_settings(kstars)
    assert simulated["0"] == {"other": 7, **EKOS_OPTIONS["Capture"]}
    tools = ("Focus", "Mount", "Align")
    assert [simulated[number] for number in "123"] == [EKOS_OPTIONS[tool] for tool in tools]
    assert other == {"0": {"guideDeviation": 2, "other": 7}}
    text = (kstars / ekos_options.SETTINGS_FILE).read_text(encoding="utf-8")
    assert "DitherPixels=1.5" in text
    assert "PHD2Port=4401" in text
    assert "CityName=Test Town" in text
    assert ekos_options.apply_options(kstars, EKOS_OPTIONS) == []


def test_only_the_simulators_mount_gets_another_name(kstars: Path) -> None:
    """The name can go back, and Spectroscopy focuses in Luminance."""
    for mount in ("Star Adventurer GTi", "Telescope Simulator"):
        assert len(ekos_options.name_devices(kstars, mount)) >= 1
        assert ekos_options.name_devices(kstars, mount) == []
        database = sqlite3.connect(kstars / ekos_options.DATABASE_FILE)
        rows = [
            database.execute(f"SELECT {columns} ORDER BY 1").fetchall()
            for columns in ("id, mount FROM opticaltrains", "profile, label FROM driver")
        ]
        locks = database.execute("SELECT Color, LockedFilter FROM filter").fetchall()
        database.close()
        assert rows == [[(1, mount), (2, "Telescope Simulator")], [(1, "Telescope Simulator"), (3, mount)]]
        assert locks == [("Spectroscopy", "Luminance"), ("Luminance", "--"), *[("None", "--")] * 6]


def test_old_filter_rows_are_renamed_and_one_too_many_is_not_kept(kstars: Path) -> None:
    """KStars drops every lock when the rows do not match the slots."""
    path = kstars / ekos_options.DATABASE_FILE
    for count in (8, 9):
        database = sqlite3.connect(path)
        database.execute("DELETE FROM filter")
        database.executemany(
            "INSERT INTO filter (Vendor, Color) VALUES (?, ?)",
            [("Filter Simulator", f"old {number}") for number in range(count)] + [("ZWO EFW", "Mine")],
        )
        database.commit()
        database.close()

        ekos_options.name_devices(kstars, "Telescope Simulator")

        database = sqlite3.connect(path)
        rows = database.execute(
            "SELECT Color, LockedFilter FROM filter WHERE Vendor LIKE 'Filter%'"
        ).fetchall()
        others = database.execute("SELECT Color FROM filter WHERE Vendor = 'ZWO EFW'").fetchall()
        database.close()
        assert (len(rows), rows[0], others) == (8, ("Spectroscopy", "Luminance"), [("Mine",)])


def test_the_old_options_can_be_put_back(kstars: Path, tmp_path: Path) -> None:
    """The first run saves both files, and ``--restore`` brings them back."""
    before = [
        (kstars / name).read_bytes() for name in (ekos_options.SETTINGS_FILE, ekos_options.DATABASE_FILE)
    ]
    arguments = ["--kstars", str(kstars), "--backups"]
    ekos_options.main([*arguments, str(tmp_path / "first")])
    (saved,) = (tmp_path / "first").iterdir()

    assert ekos_options.main([*arguments, str(tmp_path / "second"), "--restore", str(saved)]) == 0

    after = [
        (kstars / name).read_bytes() for name in (ekos_options.SETTINGS_FILE, ekos_options.DATABASE_FILE)
    ]
    assert after == before


def test_an_open_kstars_is_left_alone(kstars: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """KStars would write its own options over these when it closes."""
    monkeypatch.setattr(ekos_options, "kstars_is_open", lambda: True)

    assert ekos_options.main(["--kstars", str(kstars), "--backups", str(tmp_path / "saved")]) == 1

    assert not (tmp_path / "saved").exists()
