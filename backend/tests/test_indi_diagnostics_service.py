"""Purpose: Integration tests for the raw INDI inspection actions.

Description: `IndiDiagnosticsService` serves the three raw INDI actions
through `control.equipment` (`get_status(include=["indi_devices"])`,
`get_status(include=["indi_properties"], device_name=...)` and
`set_device_property`), which use `IndiDiagnostics`
(`wayfindinglib/drivers/indi/diagnostics.py`). These tests confirm the
full chain -- `rpc_router.py`'s three actions -> `IndiDiagnosticsService`
-> `control.equipment` -> `IndiDiagnostics` -- returns data end to end
through the real JSON-RPC endpoint.
"""

from typing import Any

from fastapi.testclient import TestClient

from backend.container import container


def _unwrap(result: Any) -> Any:
    """Unwrap a `{"status": ..., "data": ...}` RPC envelope if present.

    Returns
    -------
    unwrapped : `Any`
        ``result["data"]`` if `result` is such an envelope, else `result`
        unchanged.
    """
    if isinstance(result, dict) and "data" in result and "status" in result:
        return result["data"]
    return result


def test_telescope_indi_devices_returns_data_through_the_full_chain(client: TestClient) -> None:
    """Verify `telescope:indi_devices` reaches the real simulator session."""
    resp = client.post(
        "/api/rpc", json={"jsonrpc": "2.0", "method": "telescope:indi_devices", "params": {}, "id": "1"}
    )
    assert resp.status_code == 200
    result = _unwrap(resp.json().get("result"))
    assert isinstance(result, list)


def test_telescope_indi_properties_returns_data_through_the_full_chain(client: TestClient) -> None:
    """Verify `telescope:indi_properties` reaches the real session."""
    devices_resp = client.post(
        "/api/rpc", json={"jsonrpc": "2.0", "method": "telescope:indi_devices", "params": {}, "id": "1"}
    )
    devices = _unwrap(devices_resp.json().get("result")) or []

    resp = client.post(
        "/api/rpc",
        json={
            "jsonrpc": "2.0",
            "method": "telescope:indi_properties",
            "params": {"device_name": devices[0] if devices else "Telescope Simulator"},
            "id": "2",
        },
    )
    assert resp.status_code == 200
    assert isinstance(_unwrap(resp.json().get("result")), dict)


def _set_connection(client: TestClient) -> dict[str, Any]:
    """Ask to switch the simulated mount on, as Device Properties does.

    Returns
    -------
    reply : `dict` [`str`, `Any`]
        The JSON-RPC reply.
    """
    resp = client.post(
        "/api/rpc",
        json={
            "jsonrpc": "2.0",
            "method": "telescope:set_indi_property",
            "params": {
                "device_name": "Telescope Simulator",
                "property_name": "CONNECTION",
                "value": "On",
                "element": "CONNECT",
            },
            "id": "3",
        },
    )
    assert resp.status_code == 200
    return resp.json()


def test_telescope_set_indi_property_reaches_the_full_chain(client: TestClient) -> None:
    """Verify `telescope:set_indi_property` reaches the simulator session.

    An unknown device or property gives `False`, not an error, so a boolean
    proves that the request reached `IndiDiagnostics.set_property`. In monitor
    mode the same request is refused.
    """
    safety = container.wayfinder.control.safety
    safety.set_mode("controller", note="test", shadow_first=True)
    try:
        assert isinstance(_unwrap(_set_connection(client).get("result")), bool)
    finally:
        safety.set_mode("monitor", note="test")
    assert _set_connection(client)["error"]["data"]["code"] == "permission_denied"
