"""Purpose: Test the Sun's places the Planetarium asks for.

Description: The RPC method is called through the router, with the library's
own sky planner over a site in a settings file of the test's own, so the
places are the library's. The reference is the March equinox of 2026.
"""

import json
from datetime import datetime
from typing import Any

import pytest

from astrometricslib import AppConfiguration, Astrometrics
from backend.container import container
from backend.routers import rpc_router
from backend.services.data.stellar_service import StellarService
from backend.services.rpc_protocol import RPCRequest
from wayfindinglib import Wayfinder

pytestmark = pytest.mark.anyio


@pytest.fixture
def stellar(config_in_tmp_path: AppConfiguration, monkeypatch: pytest.MonkeyPatch) -> StellarService:
    """Serve the Sun method over a site of the test's own.

    Returns
    -------
    service : `StellarService`
        The service, put in the shared container for the test.
    """
    config_in_tmp_path.update_config({
        "Observatory.Location": {"latitude": "40.0", "longitude": "-105.0", "elevation": "1500"}
    })
    astrometrics = Astrometrics(config_in_tmp_path)
    service = StellarService(
        config_in_tmp_path,
        astrometrics=astrometrics,
        wayfinder=Wayfinder(config_in_tmp_path, astrometrics=astrometrics),
    )
    monkeypatch.setattr(container, "stellar_service", service)
    monkeypatch.setattr(container, "target_imaging_executor", None)
    return service


async def _call(params: dict[str, Any]) -> dict[str, Any]:
    """Call the method the way the HTTP route does and decode the reply.

    Returns
    -------
    body : `dict` [`str`, `Any`]
        The JSON-RPC reply.
    """
    request = RPCRequest(method="planetarium:get_sun", params=params, id=1)
    return json.loads((await rpc_router.handle_rpc(request)).body)


async def test_the_sun_is_placed_a_day_apart_around_the_time(stellar: StellarService) -> None:
    """Three places within 0.1 degree of the ephemeris, across 0 h."""
    moment = "2026-03-20T14:46:00.000Z"

    places = (await _call({"time": moment}))["result"]["data"]

    middle_ms = round(datetime.fromisoformat(moment).timestamp() * 1000)
    day_ms = 24 * 3600 * 1000
    assert [place["at_unix_ms"] for place in places] == [middle_ms - day_ms, middle_ms, middle_ms + day_ms]
    expected = [(358.76, -0.54), (359.67, -0.15), (0.58, 0.25)]
    for place, (ra, dec) in zip(places, expected, strict=True):
        assert place["ra_deg"] == pytest.approx(ra, abs=0.1)
        assert place["dec_deg"] == pytest.approx(dec, abs=0.1)


async def test_a_time_that_cannot_be_read_is_refused(stellar: StellarService) -> None:
    """The reply says what was wrong."""
    assert "Not a time" in (await _call({"time": "tonight"}))["error"]["message"]
