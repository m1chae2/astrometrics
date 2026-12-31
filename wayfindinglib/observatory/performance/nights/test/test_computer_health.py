"""Purpose: Tests of the health record of the telescope computer.

Description: The journal and the recorder's file are read and one record per
night is put together. The telescope computer is stood in for: the driver's
own journal script runs through ``sh`` against a ``journalctl`` that is
written by the test. The recorder script runs against written programs. No
test reaches another computer.
"""

import json
import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- runs the written shell scripts
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from wayfindinglib.drivers.stellarmate_interface import StellarMateInterface
from wayfindinglib.models.session.equipment_performance import NightHealth
from wayfindinglib.observatory.performance.nights import computer_health as health

SHELL = shutil.which("sh") or "/bin/sh"
RECORDER = Path(__file__).parents[4] / "drivers" / "health_recorder.sh"
NIGHT = "2026-09-24"
#: The start of the computer's first run, 8 PM on the night.
BEGAN = datetime(2026, 9, 24, 20).timestamp()
FIRST, SECOND = "a" * 32, "b" * 32


def _entry(start_id: str, running: float, clock: float, message: str | None = None) -> str:
    """Write one journal entry as ``journalctl -o json`` does.

    Returns
    -------
    line : `str`
        The JSON line.
    """
    entry = {
        "_BOOT_ID": start_id,
        "__MONOTONIC_TIMESTAMP": str(int(running * 1e6)),
        "__REALTIME_TIMESTAMP": str(int(clock * 1e6)),
    }
    if message is not None:
        entry["MESSAGE"] = message
    return json.dumps(entry)


def _journal_text() -> str:
    """Write a night with a wrong clock, a lost camera and a restart.

    Returns
    -------
    text : `str`
        What the telescope computer sends.
    """
    wrong = -4 * 86400
    second = BEGAN + 5 * 3600
    return "\n".join([
        "JOURNAL",
        _entry(FIRST, 4000.0, BEGAN + 4000.0),
        # The clock was 4 days behind until a time server answered.
        _entry(FIRST, 5.0, BEGAN + 5.0 + wrong, "usb 2-1.3: Product: Some Camera"),
        _entry(FIRST, 100.0, BEGAN + 100.0 + wrong, "usb 2-1.3: reset high-speed USB device number 4"),
        _entry(FIRST, 600.0, BEGAN + 600.0 + wrong, "hwmon hwmon1: Undervoltage detected!"),
        _entry(FIRST, 3600.0, BEGAN + 3600.0, "usb 2-1.3: USB disconnect, device number 4"),
        _entry(SECOND, 900.0, second + 900.0),
        "not json",
    ])


def _samples_text() -> str:
    """Write the recorder's lines: the power box lost power once.

    Returns
    -------
    text : `str`
        Lines of the recorder's file.
    """
    rows = [
        (60.0, "12.3", "40", "55.0"),
        (120.0, "11.9", "90", "71.0"),
        (180.0, "", "5", ""),
        (240.0, "0", "20", "60.0"),
    ]
    return "".join(
        f"{int(BEGAN)},{running},{FIRST[:8]}-{FIRST[8:]},{volts},{energy},{degrees}\n"
        for running, volts, energy, degrees in rows
    )


def _words(product: str | None) -> str | None:
    """Keep the product's own name.

    Returns
    -------
    words : `str` or `None`
        The name.
    """
    return product


def test_the_journal_is_read_with_the_clock_corrected() -> None:
    """Every time of a start comes from its last entry's clock."""
    journal = health.parse_journal(_journal_text())

    assert journal is not None
    assert [start.start_id for start in journal.starts] == [FIRST, SECOND]
    assert journal.starts[0].began == pytest.approx(BEGAN)
    assert health.parse_journal("") is None


def test_a_night_is_put_together_from_the_three_sources() -> None:
    """Events in time order, and the readings' lowest, highest and energy."""
    journal = health.parse_journal(_journal_text())
    starts = [(BEGAN + 60.0 * minute, kind) for minute, kind in (
        (1, "kstars_restart"), (90, "kstars_restart"), (2, "phd2_restart"),
    )]  # fmt: skip

    night = health.night_health(journal, health.parse_samples(_samples_text().splitlines()), starts, _words)

    record = night[NIGHT]
    assert record.lowest_voltage_v == pytest.approx(11.9)
    # 40 to 90, then the box started again from zero: 5, then 15 more.
    assert record.energy_used_wh == pytest.approx(70.0)
    assert record.highest_temperature_c == pytest.approx(71.0)
    assert record.events is not None
    assert [(event.kind, event.device, event.time.timestamp() - BEGAN) for event in record.events] == [
        ("low_voltage", None, pytest.approx(600.0)),
        ("device_lost", "Some Camera", pytest.approx(3600.0)),
        ("kstars_restart", None, pytest.approx(5400.0)),
        ("computer_restart", None, pytest.approx(5 * 3600.0)),
    ]


def test_switching_the_computer_on_for_a_night_is_no_restart() -> None:
    """The start before it ended on another night."""
    text = "\n".join([
        "JOURNAL", _entry(FIRST, 100.0, BEGAN - 86400.0), _entry(SECOND, 100.0, BEGAN)
    ])  # fmt: skip

    night = health.night_health(health.parse_journal(text), [], [], _words)

    assert night[NIGHT].events == []


def test_without_the_journal_nothing_says_what_went_wrong() -> None:
    """The readings are kept; the events are not read, not empty."""
    night = health.night_health(None, health.parse_samples(_samples_text().splitlines()), [], _words)

    assert night[NIGHT].events is None
    assert night[NIGHT].lowest_voltage_v == pytest.approx(11.9)


def test_log_file_names_give_the_program_starts(tmp_path: Path) -> None:
    """One file of Ekos or PHD2 is one start; other logs are none."""
    for name in (
        "ekos-2026-09-24T20-31-48.analyze",
        "PHD2_GuideLog_2026-09-24_203501.txt",
        "guide_log-2026-09-24T20-40-00.txt",
    ):
        (tmp_path / name).write_text("", encoding="utf-8")

    starts = health.program_starts(str(tmp_path))

    assert [kind for _, kind in starts] == ["kstars_restart", "phd2_restart"]
    assert starts[0][0] == pytest.approx(datetime(2026, 9, 24, 20, 31, 48).timestamp())


def _write_program(folder: Path, name: str, body: str) -> None:
    """Write a stand-in program."""
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / name
    program.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    program.chmod(0o755)


def _run_on_stand_in(script: str, home: Path, programs: Path, *arguments: str) -> str:
    """Run a shell script as the stand-in telescope computer would.

    Returns
    -------
    output : `str`
        What it printed.
    """
    if sys.platform == "win32":
        pytest.skip("The script runs on the telescope computer, which is Linux.")
    environment = {
        "HOME": str(home),
        "PATH": f"{programs}{os.pathsep}{os.environ['PATH']}",
        "HEALTH_PROC": str(home / "proc"),
        "HEALTH_SYS": str(home / "sys"),
    }
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        [SHELL, "-c", script, *arguments],
        env=environment, capture_output=True, text=True, timeout=30, check=True,
    ).stdout  # fmt: skip


def _journalctl(programs: Path, kernel_readable: bool = True) -> None:
    """Write a ``journalctl`` that answers as the Raspberry Pi's does."""
    lines = programs / "kernel.json"
    programs.mkdir(parents=True, exist_ok=True)
    lines.write_text(
        _entry(FIRST, 600.0, BEGAN + 600.0, "hwmon hwmon1: Undervoltage detected!") + "\n"
        + _entry(FIRST, 700.0, BEGAN + 700.0, "wlan0: associated with a private network") + "\n",
        encoding="utf-8",
    )  # fmt: skip
    access = "echo a kernel line" if kernel_readable else ":"
    _write_program(programs, "journalctl", "\n".join([
        'case "$*" in',
        f'  *--list-boots*) echo "IDX BOOT ID FIRST ENTRY"; echo " 0 {FIRST} Thu 2026-09-24" ;;',
        f'  *"-o cat"*) {access} ;;',
        f'  *"-k -q -o json"*) cat "{lines}" ;;',
        f"  *\"-n 1 -q -o json\"*) echo '{_entry(FIRST, 4000.0, BEGAN + 4000.0)}' ;;",
        "esac",
    ]))  # fmt: skip


def _transport(home: Path, programs: Path) -> StellarMateInterface:
    """Make a driver whose commands run on the stand-in.

    Returns
    -------
    driver : `StellarMateInterface`
        The driver, with no connection of its own.
    """
    driver = StellarMateInterface.__new__(StellarMateInterface)
    driver.run_remote_command = lambda script: _run_on_stand_in(script, home, programs)  # type: ignore[method-assign]
    return driver


def test_the_drivers_script_sends_only_the_health_lines(tmp_path: Path) -> None:
    """Other log messages stay on the computer."""
    _journalctl(tmp_path / "programs")
    driver = _transport(tmp_path, tmp_path / "programs")

    text = driver.read_health_journal(8)

    assert "private network" not in text
    journal = health.parse_journal(text)
    assert journal is not None
    assert [message for _, message in journal.starts[0].lines] == ["hwmon hwmon1: Undervoltage detected!"]


def test_a_login_that_may_not_read_the_log_sends_nothing(tmp_path: Path) -> None:
    """Nothing is read, which is not the same as nothing wrong."""
    _journalctl(tmp_path / "programs", kernel_readable=False)

    assert _transport(tmp_path, tmp_path / "programs").read_health_journal(8) == ""


def _stand_in_computer(home: Path) -> Path:
    """Write the files and programs the recorder reads.

    Returns
    -------
    programs : `pathlib.Path`
        The folder of the stand-in programs.
    """
    (home / "proc" / "sys" / "kernel" / "random").mkdir(parents=True)
    (home / "proc" / "uptime").write_text("321.50 900.00\n", encoding="utf-8")
    (home / "proc" / "sys" / "kernel" / "random" / "boot_id").write_text(
        f"{FIRST[:8]}-{FIRST[8:]}\n", encoding="utf-8"
    )
    (home / "sys" / "class" / "thermal" / "thermal_zone0").mkdir(parents=True)
    (home / "sys" / "class" / "thermal" / "thermal_zone0" / "temp").write_text("61234\n", encoding="utf-8")
    programs = home / "programs"
    _write_program(programs, "indi_getprop", (
        # As the real one answers when "*" stands for the device.
        'case "$*" in *SENSOR_VOLTAGE*) echo "Pegasus PPBA.POWER_SENSORS.SENSOR_VOLTAGE=12.20" ;; '
        '*STATS_WATT_HOURS*) echo "Pegasus PPBA.POWER_STATISTICS.STATS_WATT_HOURS=41.5" ;; esac'
    ))  # fmt: skip
    # Like the real one, it replaces the whole table at once, after reading it.
    write = 'cat > "$HOME/new" && mv "$HOME/new" "$HOME/crontab"'
    _write_program(programs, "crontab", f'if [ "$1" = -l ]; then cat "$HOME/crontab"; else {write}; fi')
    return programs


def test_the_recorder_writes_one_line_and_trims_its_file(tmp_path: Path) -> None:
    """The line is what the app reads, and the file stays small."""
    programs = _stand_in_computer(tmp_path)
    record = tmp_path / ".local" / "share" / "astrometrics-health" / "health.csv"
    script = RECORDER.read_text(encoding="utf-8")

    _run_on_stand_in(script, tmp_path, programs, "health_recorder.sh", "record")

    [sample] = health.parse_samples(record.read_text(encoding="utf-8").splitlines())
    assert (sample.running_s, sample.start_id) == (pytest.approx(321.5), FIRST)
    assert (sample.voltage_v, sample.energy_wh, sample.temperature_c) == (12.2, 41.5, 61.2)

    record.write_text("1,1,x,1,1,1\n" * 20000, encoding="utf-8")
    _run_on_stand_in(script, tmp_path, programs, "health_recorder.sh", "record")
    assert len(record.read_text(encoding="utf-8").splitlines()) == 10000


def test_the_recorder_installs_once_and_removes_itself(tmp_path: Path) -> None:
    """Other lines of the user's crontab are kept."""
    programs = _stand_in_computer(tmp_path)
    (tmp_path / "crontab").write_text("0 1 * * * backup\n", encoding="utf-8")
    command = f'sh "{RECORDER}"'

    for _ in range(2):
        _run_on_stand_in(f"{command} install", tmp_path, programs)

    lines = (tmp_path / "crontab").read_text(encoding="utf-8").splitlines()
    program = tmp_path / ".local" / "bin" / "astrometrics-health"
    # One line each, also after a second install.
    assert lines == [
        "0 1 * * * backup",
        f'* * * * * sh "{program}" record',
        f'@reboot sh "{program}" boot',
    ]
    assert (tmp_path / ".local" / "bin" / "astrometrics-health").exists()

    _run_on_stand_in(f"{command} remove", tmp_path, programs)
    assert (tmp_path / "crontab").read_text(encoding="utf-8") == "0 1 * * * backup\n"
    assert not (tmp_path / ".local" / "bin" / "astrometrics-health").exists()


def test_a_record_with_no_readings_is_all_unknown() -> None:
    """Every value says it was not read."""
    assert NightHealth().model_dump() == {
        "lowest_voltage_v": None, "energy_used_wh": None, "highest_temperature_c": None, "events": None,
    }  # fmt: skip


@pytest.mark.parametrize(
    ("counts", "used"), [([], None), ([5.0], None), ([10.0, 12.5], 2.5), ([50.0, 3.0], 3.0)]
)
def test_the_energy_counts_from_the_running_total(counts: list[float], used: Any) -> None:
    """A count that fell started again from zero."""
    assert health._energy_used(counts) == used


def test_the_recorders_file_is_copied_from_where_the_recorder_writes_it(tmp_path: Path) -> None:
    """The listing finds the file the script made; the copy takes it."""
    home = tmp_path / "telescope"
    programs = _stand_in_computer(home)
    _run_on_stand_in(RECORDER.read_text(encoding="utf-8"), home, programs, "health_recorder.sh", "record")
    driver = _transport(home, programs)
    driver.host_alias = "telescope"
    driver._run_command = lambda command: _run_on_stand_in(command[-1], home, programs)  # type: ignore[method-assign]

    def copy(remote_path: str, local_path: str, *_rest: Any) -> bool:
        """Copy the folder's health files, as rsync would.

        Returns
        -------
        copied : `bool`
            Always `True`.
        """
        for source in Path(remote_path).glob("health*.csv"):
            shutil.copy2(source, local_path)
        return True

    driver._run_rsync = copy  # type: ignore[method-assign]

    [path] = driver.download_health_record(str(tmp_path / "copied"))

    [sample] = health.parse_samples(Path(path).read_text(encoding="utf-8").splitlines())
    assert sample.voltage_v == pytest.approx(12.2)
