"""Purpose: Test reading the skyline scan's map for the Planetarium.

Description: The maps are written with the scan script's own writer into a
folder of the test's own, so the format is the script's. The script is loaded
from its file and nothing of it runs. The zones, the telescope's limit and
the pictures are stand-ins; no telescope is connected or reached.
"""

import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import ConfigurationError
from backend.container import container
from backend.routers import rpc_router
from backend.services.observatory.skyline_map_service import SCAN_QUIET_S, SkylineMapService, scan_order
from backend.services.rpc_protocol import RPCRequest

pytestmark = pytest.mark.anyio

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "skyline_scan.py"
START = datetime(2026, 12, 30, 17, 0, tzinfo=UTC)


@pytest.fixture
def scan(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Load the scan script, without leaving compiled files beside it.

    Returns
    -------
    module : `~types.ModuleType`
        The script as a module.
    """
    spec = importlib.util.spec_from_file_location("skyline_scan_for_backend_test", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


class _Clock:
    """A clock the test sets, starting at the present."""

    def __init__(self) -> None:
        """Start now, which is when the test writes its files."""
        self.ahead_s = 0.0

    def __call__(self) -> float:
        """Give the time.

        Returns
        -------
        seconds : `float`
            Seconds since 1970.
        """
        return datetime.now(UTC).timestamp() + self.ahead_s


def _service(
    folder: Path, clock: _Clock | None = None, **sources: Any
) -> tuple[SkylineMapService, list[int]]:
    """Make a service over a folder, counting the changes it tells.

    Returns
    -------
    service, changes : `SkylineMapService`, `list` [`int`]
        The service and one entry for each told change.
    """
    changes: list[int] = []
    service = SkylineMapService(
        folder, on_change=lambda: changes.append(1), clock=clock or _Clock(), **sources
    )
    return service, changes


def _write(scan: ModuleType, folder: Path, spots: list[tuple[int, int, str]], **more: Any) -> Any:
    """Write spots as a running scan does, one after the other.

    Returns
    -------
    sky_map : `SkyMap`
        The script's map, to add more to.
    """
    sky_map = scan.SkyMap(folder, is_fine=False)
    for number, (azimuth, height, state) in enumerate(spots):
        sky_map.add((azimuth, height), state, START + timedelta(seconds=10 * number), **more)
    return sky_map


def test_the_order_is_the_scripts(scan: ModuleType) -> None:
    """The planned spots and the current one follow the script's own order."""
    assert scan_order(False) == scan.map_order(False)
    assert scan_order(True) == scan.map_order(True)


def test_with_no_file_the_answer_is_empty(tmp_path: Path) -> None:
    """No scan yet is not an error."""
    service, changes = _service(tmp_path / "skyline")

    service.look()

    assert service.get_skyline_map() == {
        "version": "",
        "scanning": False,
        "azimuth_step_deg": 10,
        "height_step_deg": 5,
        "cells": [],
        "min_altitude_deg": 0.0,
        "spots": [],
        "planned": [],
        "current": None,
    }
    assert changes == []


def test_a_running_scan_shows_what_is_done_and_what_comes(scan: ModuleType, tmp_path: Path) -> None:
    """The spots, those still to come and the one being looked at."""
    order = scan.map_order(False)
    service, _ = _service(tmp_path)
    _write(scan, tmp_path, [(*order[0], "blocked"), (*order[1], "thin")], doubtful=True, numbers={"a": 1})

    answer = service.get_skyline_map()

    assert answer["spots"][0] == {
        "azimuth_deg": order[0][0],
        "height_deg": order[0][1],
        "state": "blocked",
        "doubtful": True,
    }
    assert answer["scanning"]
    assert answer["current"] == {"azimuth_deg": order[2][0], "height_deg": order[2][1]}
    assert len(answer["planned"]) == len(order) - 2


def test_after_a_spot_that_was_skipped_the_next_is_current(scan: ModuleType, tmp_path: Path) -> None:
    """A spot the scan may not look at is saved, and it goes on."""
    order = scan.map_order(False)
    service, _ = _service(tmp_path)
    _write(scan, tmp_path, [(*order[0], "clear"), (*order[1], "not_measured")])

    answer = service.get_skyline_map()

    assert answer["current"] == {"azimuth_deg": order[2][0], "height_deg": order[2][1]}
    assert [spot["state"] for spot in answer["spots"]] == ["clear", "not_measured"]


def test_a_broken_file_gives_the_last_good_map(scan: ModuleType, tmp_path: Path) -> None:
    """A file cut off in the middle, or of another shape, changes nothing."""
    service, _changes = _service(tmp_path)
    _write(scan, tmp_path, [(285, 25, "clear")])
    good = service.get_skyline_map()
    path = tmp_path / "skyline_map.json"

    for text in (path.read_text()[:40], json.dumps({"spots": [{"height": 1}]}), "[]"):
        path.write_text(text)
        service.look()
        assert service.get_skyline_map()["spots"] == good["spots"]
        assert service.get_skyline_map()["version"] == good["version"]


def test_a_change_is_told_once_and_again_when_the_scan_goes_quiet(scan: ModuleType, tmp_path: Path) -> None:
    """An app reads again after each write, and when the scan has stopped."""
    clock = _Clock()
    service, changes = _service(tmp_path, clock)
    sky_map = _write(scan, tmp_path, [(285, 25, "clear")])

    service.look()
    service.look()
    assert len(changes) == 1
    sky_map.add((285, 30), "blocked", START)
    service.look()
    assert len(changes) == 2

    clock.ahead_s = SCAN_QUIET_S + 1
    service.look()
    service.look()
    assert len(changes) == 3
    quiet = service.get_skyline_map()
    assert (quiet["scanning"], quiet["planned"], quiet["current"]) == (False, [], None)
    assert len(quiet["spots"]) == 2


async def test_the_app_reads_the_map_over_rpc(
    scan: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The method answers with the spots."""
    _write(scan, tmp_path, [(285, 25, "clear")])
    monkeypatch.setattr(container, "skyline_map_service", _service(tmp_path)[0])
    monkeypatch.setattr(container, "target_imaging_executor", None)

    request = RPCRequest(method="observatory:get_skyline_map", params={}, id=1)
    reply = json.loads((await rpc_router.handle_rpc(request)).body)

    assert [spot["state"] for spot in reply["result"]["data"]["spots"]] == ["clear"]


def _cells(service: SkylineMapService, view: str = "even") -> dict[tuple[int, int], Any]:
    """File the answered cells by azimuth and height.

    Returns
    -------
    cells : `dict`
        Each cell by its middle.
    """
    cells = service.get_skyline_map(view)["cells"]
    return {(cell["azimuth_deg"], cell["height_deg"]): cell for cell in cells}


def _telescope(altitude: float, is_enabled: bool = True) -> Any:
    """Stand in for the telescope in use.

    Returns
    -------
    telescope : `types.SimpleNamespace`
        With the two fields that are read.
    """
    return SimpleNamespace(altitude_limits_enabled=is_enabled, min_altitude_deg=altitude)


def test_the_stored_zones_are_shown_with_no_scan_and_no_telescope(tmp_path: Path) -> None:
    """The skyline belongs to the place: it needs no connected equipment."""
    zones = [{"azimuth_start_deg": 0.0, "azimuth_end_deg": 10.0, "min_clear_altitude_deg": 52.5}]
    service, _ = _service(tmp_path / "skyline", zones=lambda: zones)

    answer = service.get_skyline_map()
    cells = _cells(service)

    assert answer["version"] != ""
    assert (cells[5, 50]["state"], cells[5, 50]["source"]) == ("blocked", "zone")
    assert cells[5, 55]["state"] == "clear"
    assert cells[95, 30]["state"] == "unknown"


def test_the_minimum_altitude_is_given_and_marks_the_cells_under_it(tmp_path: Path) -> None:
    """It follows the setting; off or unreadable means none."""
    telescope = [_telescope(15.0)]
    zones = [{"azimuth_start_deg": 0.0, "azimuth_end_deg": 10.0, "min_clear_altitude_deg": 52.5}]
    service, _ = _service(tmp_path, zones=lambda: zones, telescope=lambda: telescope[0])

    first = service.get_skyline_map()
    assert first["min_altitude_deg"] == pytest.approx(15.0)
    assert _cells(service)[5, 10]["state"] == "below_limit"
    assert _cells(service)[5, 15]["state"] == "blocked"

    for changed in (_telescope(15.0, is_enabled=False), _telescope(-90.0), None):
        telescope[0] = changed
        answer = service.get_skyline_map()
        assert answer["min_altitude_deg"] == pytest.approx(0.0)
        assert answer["version"] != first["version"]
        assert _cells(service)[5, 10]["state"] == "blocked"

    def refuse() -> None:
        """Answer as with no equipment set up.

        Raises
        ------
        ConfigurationError
            Always.
        """
        raise ConfigurationError("No telescope and camera are in use.")

    unset, _ = _service(tmp_path, telescope=refuse)
    assert unset.get_skyline_map()["min_altitude_deg"] == pytest.approx(0.0)


class _Pictures:
    """A stand-in for the reader of the pictures."""

    def __init__(self, *pointings: tuple[str, float, float]) -> None:
        """Hold these pictures."""
        self.found = frozenset(pointings)
        self.refreshes = 0

    def pointings(self) -> frozenset[tuple[str, float, float]]:
        """Give the pictures.

        Returns
        -------
        pointings : `frozenset`
            Night, azimuth and height.
        """
        return self.found

    def refresh(self) -> None:
        """Count the asking."""
        self.refreshes += 1


def test_only_pictures_since_the_spot_was_set_up_count(scan: ModuleType, tmp_path: Path) -> None:
    """From the night of the first reading, or the date beside the map."""
    first_night = observing_night_id(START.timestamp())
    before = observing_night_id((START - timedelta(days=3)).timestamp())
    pictures = _Pictures((first_night, 96.0, 46.0), (before, 125.0, 45.0))
    _write(scan, tmp_path, [(285, 25, "clear")])
    clock = _Clock()
    clock.ahead_s = SCAN_QUIET_S + 1  # no scan is running
    service, _ = _service(tmp_path, clock, pictures=pictures)

    cells = _cells(service)
    assert (cells[95, 45]["state"], cells[95, 45]["source"]) == ("clear", "picture")
    assert cells[125, 45]["state"] == "unknown"

    (tmp_path / "skyline_map_spot.json").write_text(json.dumps({"spot_since": before}))
    assert _cells(service)[125, 45]["state"] == "clear"

    (tmp_path / "skyline_map_spot.json").write_text("not a date")
    assert _cells(service)[125, 45]["state"] == "unknown"


def test_pictures_are_read_only_once_the_map_was_asked_for(tmp_path: Path) -> None:
    """Nothing reads the library for an app that draws no map."""
    pictures = _Pictures()
    service, _ = _service(tmp_path, pictures=pictures)

    service.look()
    assert pictures.refreshes == 0
    service.get_skyline_map()
    service.look()
    assert pictures.refreshes == 2


async def test_the_raw_view_is_asked_for_over_rpc(
    scan: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lone twig view among clear ones: thin when even, blocked when raw."""
    spots = [(azimuth, height, "clear") for azimuth in (275, 285, 295) for height in (25, 30)]
    sky_map = _write(scan, tmp_path, spots, numbers={"level": 1.0, "lost_share": 0.0})
    sky_map.add((285, 30), "blocked", START, numbers={"level": 0.6, "lost_share": 0.18})
    clock = _Clock()
    clock.ahead_s = SCAN_QUIET_S + 1
    monkeypatch.setattr(container, "skyline_map_service", _service(tmp_path, clock)[0])
    monkeypatch.setattr(container, "target_imaging_executor", None)

    states = {}
    for params in ({}, {"view": "raw"}):
        request = RPCRequest(method="observatory:get_skyline_map", params=params, id=1)
        reply = json.loads((await rpc_router.handle_rpc(request)).body)
        cells = reply["result"]["data"]["cells"]
        states[params.get("view", "even")] = next(
            cell["state"] for cell in cells if (cell["azimuth_deg"], cell["height_deg"]) == (285, 30)
        )

    assert states == {"even": "thin", "raw": "blocked"}
