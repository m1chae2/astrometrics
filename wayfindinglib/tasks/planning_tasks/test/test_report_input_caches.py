"""Tests for the kept inputs of the target report.

The Ekos session records are decoded for every report and do not depend on a
new frame of the target, so they are kept until they are written. This test
checks that a write, or an unreadable version, reads them again.
"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import AppConfiguration
from wayfindinglib.tasks.planning_tasks import target_report_tasks
from wayfindinglib.tasks.planning_tasks.target_report_tasks import _read_ekos_contexts


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppConfiguration:
    """Give a configuration whose library is a temporary folder.

    Returns
    -------
    config : `AppConfiguration`
        The configuration. The kept inputs start empty.
    """
    library = tmp_path / "library"
    library.mkdir()
    configuration = AppConfiguration()
    configuration.update_config({"Image Library": {"path": str(library)}})
    monkeypatch.setattr(target_report_tasks, "_EKOS_CONTEXT_CACHE", target_report_tasks.VersionedCache())
    return configuration


class _Records:
    """Stands in for the control record store: one counter."""

    def __init__(self) -> None:
        """Start the counter at zero."""
        self.counter: dict[str, int] | None = {"ekos_session_contexts": 0}

    def data_versions(self, tables: Any = ()) -> dict[str, int] | None:
        """Give the counter.

        Returns
        -------
        versions : `dict` or `None`
            The counter, or `None` when it cannot be read.
        """
        return self.counter


def test_the_ekos_records_are_read_again_only_after_a_write(config: AppConfiguration) -> None:
    """The session records are kept until their write counter changes."""
    records = _Records()
    reads = []

    def get_all(dataset_type: str) -> list[str]:
        """Count a read and give the records.

        Returns
        -------
        contexts : `list`
            The records.
        """
        reads.append(dataset_type)
        return [f"context-{len(reads)}"]

    butler = SimpleNamespace(control_records=records, get_all=get_all)
    assert _read_ekos_contexts(butler, config) == ["context-1"]
    assert _read_ekos_contexts(butler, config) == ["context-1"]
    records.counter = {"ekos_session_contexts": 1}
    assert _read_ekos_contexts(butler, config) == ["context-2"]
    records.counter = None
    assert _read_ekos_contexts(butler, config) == ["context-3"]
    assert _read_ekos_contexts(butler, config) == ["context-4"]
