"""Purpose: Test reading, saving and removing the keep-out zones over RPC.

Description: `EquipmentService` runs over the library's real settings code and
a settings file in the test's own folder, never the user's. The tests call the
RPC methods through the router, so the input check, the refusal replies and
the "settings changed" event are covered too.
"""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from astrometricslib import AppConfiguration
from backend.container import container
from backend.routers import rpc_router
from backend.services.observatory.equipment_service import EquipmentService
from backend.services.rpc_protocol import RPCRequest
from wayfindinglib.data_access.equipment_catalog_reader import get_equipment_catalog
from wayfindinglib.data_access.equipment_settings_file import active_horizon_zones
from wayfindinglib.observatory.control.equipment_activation import get_settings, update_settings

pytestmark = pytest.mark.anyio


def _zone(start: float, end: float, altitude: float) -> dict[str, float]:
    """Build a zone as a request holds it.

    Returns
    -------
    zone : `dict` [`str`, `float`]
        The zone.
    """
    return {"azimuth_start_deg": start, "azimuth_end_deg": end, "min_clear_altitude_deg": altitude}


#: As the skyline scan writes them: the north zone starts below 0, and zones
#: touch.
SCAN_ZONES = [_zone(-5.0, 5.0, 90.0), _zone(5.0, 15.0, 35.0), _zone(345.0, 355.0, 20.0)]


@pytest.fixture
def settings_file(config_in_tmp_path: AppConfiguration) -> AppConfiguration:
    """Describe one telescope and camera in a settings file of the test's own.

    Returns
    -------
    config : `AppConfiguration`
        The settings.
    """
    config_in_tmp_path.update_config({
        "Observatory.Telescope": {"models": "Rig A", "focal_length_mm": "300.0"},
        "Observatory.Telescope.Rig A": {"focal_length_mm": "450.0", "min_altitude_deg": "20.0"},
        "Observatory.Camera": {"models": "Cam A"},
        "Observatory.Camera.Cam A": {
            "pixel_size_um": "3.76",
            "sensor_width_px": "300",
            "sensor_height_px": "200",
        },
    })
    return config_in_tmp_path


@pytest.fixture
def service(settings_file: AppConfiguration, monkeypatch: pytest.MonkeyPatch) -> EquipmentService:
    """Serve the zone methods over the temporary settings.

    Returns
    -------
    service : `EquipmentService`
        The service, put in the shared container for the test.
    """
    context = SimpleNamespace(
        config=settings_file,
        active_telescope=lambda: get_equipment_catalog(settings_file).active_telescope(),
        active_camera=lambda: get_equipment_catalog(settings_file).active_camera(),
        astrometrics=SimpleNamespace(
            equipment=SimpleNamespace(get_default=lambda: None, get=lambda configuration_id: None)
        ),
    )
    observatory = SimpleNamespace(
        equipment=SimpleNamespace(
            get_settings=lambda: get_settings(context),
            update_settings=lambda settings, **changes: update_settings(context, settings, **changes),
        )
    )
    service = EquipmentService(observatory, configurations=MagicMock(), config=settings_file)
    monkeypatch.setattr(container, "equipment_service", service)
    monkeypatch.setattr(container, "target_imaging_executor", None)
    monkeypatch.setattr(container, "astrometrics_service", MagicMock())
    return service


async def _call(method: str, params: dict[str, Any]) -> dict[str, Any]:
    """Call an RPC method the way the HTTP route does and decode the reply.

    Returns
    -------
    body : `dict` [`str`, `Any`]
        The JSON-RPC reply.
    """
    response = await rpc_router.handle_rpc(RPCRequest(method=method, params=params, id=1))
    return json.loads(response.body)


def _sections(config: AppConfiguration) -> dict[str, dict[str, str]]:
    """Read every setting as the file holds it now.

    Returns
    -------
    sections : `dict`
        Each section's keys and values.
    """
    return AppConfiguration().get_all_config()


def _saved_file(config: AppConfiguration) -> Path:
    """Give the settings file.

    Returns
    -------
    path : `Path`
        Its path.
    """
    return Path(config.config_file_path or config._find_config_file())


async def test_zones_are_saved_read_back_and_removed(
    service: EquipmentService, settings_file: AppConfiguration
) -> None:
    """A round trip; the planner reads the same zones."""
    before = _sections(settings_file)

    saved = (await _call("observatory:set_horizon_zones", {"zones": SCAN_ZONES}))["result"]["data"]
    assert saved == {"zones": SCAN_ZONES, "previous": [], "backup": None}
    assert (await _call("observatory:get_horizon_zones", {}))["result"]["data"] == SCAN_ZONES
    assert [zone.model_dump() for zone in active_horizon_zones(settings_file)] == SCAN_ZONES

    # Nothing but the one new key changed.
    after = _sections(settings_file)
    del after["Observatory.Telescope.Rig A"]["horizon_zones"]
    assert after == before
    container.astrometrics_service.broadcast_library_changed.assert_called_once_with(
        "settings", "observatory:set_horizon_zones"
    )

    cleared = (await _call("observatory:clear_horizon_zones", {}))["result"]["data"]
    assert cleared["zones"] == []
    assert cleared["previous"] == SCAN_ZONES
    assert (await _call("observatory:get_horizon_zones", {}))["result"]["data"] == []


async def test_replaced_zones_are_kept_in_a_file(
    service: EquipmentService, settings_file: AppConfiguration
) -> None:
    """The file beside the settings holds what was there, to put it back."""
    await _call("observatory:set_horizon_zones", {"zones": SCAN_ZONES})
    second = (await _call("observatory:set_horizon_zones", {"zones": [_zone(90.0, 100.0, 40.0)]}))["result"][
        "data"
    ]

    backup = Path(second["backup"])
    assert backup.parent == _saved_file(settings_file).parent
    assert json.loads(backup.read_text(encoding="utf-8")) == SCAN_ZONES
    restored = await _call("observatory:set_horizon_zones", {"zones": json.loads(backup.read_text())})
    assert restored["result"]["data"]["zones"] == SCAN_ZONES


@pytest.mark.parametrize(
    ("zones", "words"),
    [
        ([], "at least one zone"),
        ([_zone(20.0, 20.0, 30.0)], "start below the end"),
        ([_zone(355.0, 5.0, 30.0)], "start below the end"),
        ([_zone(0.0, 360.0, 30.0)], "less than a full turn"),
        ([_zone(400.0, 410.0, 30.0)], "-360 to 360"),
        ([_zone(10.0, 20.0, 91.0)], "0 to 90"),
        ([_zone(10.0, 20.0, -1.0)], "0 to 90"),
        ([_zone(10.0, 20.0, 30.0), _zone(19.0, 25.0, 30.0)], "overlap"),
        # Across north: -5 to 5 covers 355 to 360 too.
        ([_zone(-5.0, 5.0, 30.0), _zone(350.0, 356.0, 30.0)], "overlap"),
        ([_zone(355.0, 360.0, 30.0), _zone(-10.0, -4.0, 30.0)], "overlap"),
        ([_zone(0.0, 100.0, 30.0), _zone(10.0, 20.0, 30.0)], "overlap"),
        ([{"azimuth_start_deg": 1.0}], "does not fit"),
    ],
)
async def test_zones_that_do_not_fit_are_refused_and_nothing_is_saved(
    service: EquipmentService,
    settings_file: AppConfiguration,
    zones: list[dict[str, float]],
    words: str,
) -> None:
    """A bad list is answered with the reason, and the file is as it was."""
    before = _saved_file(settings_file).read_text(encoding="utf-8")

    reply = await _call("observatory:set_horizon_zones", {"zones": zones})

    assert words in reply["error"]["message"]
    assert _saved_file(settings_file).read_text(encoding="utf-8") == before
    assert list(_saved_file(settings_file).parent.glob("horizon_zones_before_*")) == []


async def test_with_no_equipment_there_are_no_zones(
    config_in_tmp_path: AppConfiguration, service: EquipmentService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reading is a quiet empty list, not an error."""
    from astrometricslib.exceptions import ConfigurationError

    def refuse() -> None:
        """Answer as the library does with no telescope in use.

        Raises
        ------
        ConfigurationError
            Always.
        """
        raise ConfigurationError("No telescope and camera are in use.")

    monkeypatch.setattr(service._observatory.equipment, "get_settings", refuse)

    assert (await _call("observatory:get_horizon_zones", {}))["result"]["data"] == []
