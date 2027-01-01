"""Purpose: Tests that the computer's health reaches a night's results.

Description: `collect_health` reads from a stand-in for the telescope computer,
stores one record per night in a temporary library, and
`observatory.performance` gives it. No test reaches another computer.
"""

import json
import os
import shutil
from datetime import datetime
from pathlib import Path

import pytest

from wayfindinglib.api.observatory import Observatory
from wayfindinglib.observatory.performance.nights import computer_health as health

NIGHT = "2026-09-24"
BEGAN = datetime(2026, 9, 24, 20).timestamp()
"""When the stand-in computer started, 8 PM on the night."""


class _TelescopeComputer:
    """A stand-in for the driver's two reads."""

    def __init__(self) -> None:
        """Start with a low-voltage warning and one recorder reading."""
        entry = {"_BOOT_ID": "a" * 32, "__MONOTONIC_TIMESTAMP": "600000000"}
        entry |= {"__REALTIME_TIMESTAMP": str(int((BEGAN + 600) * 1e6))}
        self.journal = "JOURNAL\n" + json.dumps(entry | {"MESSAGE": "hwmon hwmon1: Undervoltage detected!"})
        self.record = f"{int(BEGAN)},60,{'a' * 32},11.9,40,55.0\n"

    def read_health_journal(self, starts: int) -> str:
        """Give the written journal.

        Returns
        -------
        text : `str`
            The text.
        """
        return self.journal

    def download_health_record(self, destination_dir: str) -> list[str]:
        """Write the recorder's file, when there is one.

        Returns
        -------
        paths : `list` [`str`]
            The file.
        """
        if not self.record:
            return []
        os.makedirs(destination_dir, exist_ok=True)
        path = os.path.join(destination_dir, "health.csv")
        Path(path).write_text(self.record, encoding="utf-8")
        return [path]


def test_the_copy_stores_a_night_that_performance_gives(
    observatory: Observatory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A night with only a health record is a night, and is kept."""
    context = observatory._context
    computer = _TelescopeComputer()
    monkeypatch.setattr(type(context), "remote_transfer_driver", property(lambda self: computer))
    logs = str(tmp_path / "logs")

    assert health.collect_health(context, logs) == [NIGHT]

    night = observatory.performance.get(NIGHT)
    assert night is not None
    assert night.health is not None
    assert night.health.lowest_voltage_v == pytest.approx(11.9)
    assert [event.kind for event in night.health.events or []] == ["low_voltage"]
    assert [item.night for item in observatory.performance.query().items] == [NIGHT]

    # A second copy gives the same record; one that reads less keeps it.
    health.collect_health(context, logs)
    assert observatory.performance.get(NIGHT) == night
    computer.journal, computer.record = "", ""
    shutil.rmtree(tmp_path / "logs" / "health")
    health.collect_health(context, logs)
    assert observatory.performance.get(NIGHT) == night


def test_a_driver_without_the_reads_stores_nothing(
    observatory: Observatory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A telescope computer the app cannot read this from is left out."""
    context = observatory._context
    monkeypatch.setattr(type(context), "remote_transfer_driver", property(lambda self: object()))

    assert health.collect_health(context, str(tmp_path)) == []
