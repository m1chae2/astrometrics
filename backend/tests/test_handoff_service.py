"""Tests for HandoffService and cross-device continuity endpoints.

Validates the thread-safe active workspace continuity store, WebSocket
event dispatching, GSConnect beam bridging, and the corresponding REST API
endpoints used by desktop and mobile companion applications.
"""

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from astrometricslib.exceptions import (
    ExternalServiceError,
    InvalidArgumentError,
)
from backend.services.infrastructure.handoff_service import HandoffService


def test_handoff_service_defaults() -> None:
    """Verify default initialization values in HandoffService.

    Ensures initial mode is set to 'Image Viewer' and coordinate/telemetry
    structures are initialized cleanly.
    """
    service = HandoffService()
    state = service.get_state()
    assert state["active_mode"] == "Image Viewer"
    assert state["selected_target"] is None
    assert state["origin_device"] == "desktop"
    assert "coordinates" in state
    assert "telemetry" in state


def test_handoff_service_update_and_broadcast() -> None:
    """Verify state mutation and WebSocket broadcast trigger.

    Checks that updates to active mode, target designation, and coordinates
    are reflected in the state snapshot and emitted to connected clients.
    """
    mock_socket_mgr = MagicMock()
    service = HandoffService(socket_manager=mock_socket_mgr)

    updated = service.update_state(
        active_mode="Planetarium",
        selected_target="M31",
        coordinates={"ra_hours": 0.712, "dec_degrees": 41.27},
        origin_device="mobile",
    )

    assert updated["active_mode"] == "Planetarium"
    assert updated["selected_target"] == "M31"
    assert updated["coordinates"]["ra_hours"] == pytest.approx(0.712)
    assert updated["origin_device"] == "mobile"

    mock_socket_mgr.broadcast_ui_event_sync.assert_called_once_with("handoff", updated)


def _call(client: TestClient, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Call one RPC method through ``/api/rpc`` and return the reply body.

    Parameters
    ----------
    client : `~fastapi.testclient.TestClient`
        The test client.
    method : `str`
        The RPC method name.
    params : `dict`, optional
        The method's parameters.

    Returns
    -------
    body : `dict`
        The JSON-RPC reply.
    """
    response = client.post(
        "/api/rpc", json={"jsonrpc": "2.0", "method": method, "params": params or {}, "id": method}
    )
    assert response.status_code == 200
    return response.json()


def test_handoff_state_methods_via_rpc(client: TestClient) -> None:
    """Check ``handoff:get_state`` and ``handoff:update_state`` over RPC.

    Ensures the RPC layer serializes and updates the workspace continuity
    state properly.
    """
    initial_state = _call(client, "handoff:get_state")["result"]["data"]
    assert "active_mode" in initial_state

    payload: dict[str, Any] = {
        "active_mode": "Planetarium",
        "selected_target": "Vega",
        "coordinates": {"ra_hours": 18.61, "dec_degrees": 38.78},
        "origin_device": "mobile",
    }
    posted_state = _call(client, "handoff:update_state", payload)["result"]["data"]
    assert posted_state["selected_target"] == "Vega"
    assert posted_state["active_mode"] == "Planetarium"

    assert _call(client, "handoff:get_state")["result"]["data"]["selected_target"] == "Vega"


def _png_bytes(width: int, height: int) -> bytes:
    """Build the start of a PNG file: its signature and header chunk.

    Parameters
    ----------
    width, height : `int`
        The picture size to write in the header.

    Returns
    -------
    data : `bytes`
        Enough of a PNG for the size to be read back.
    """
    import struct

    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height)


def test_capture_window_waits_for_the_app_to_save(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The call sends the file path and returns once the app has written it."""
    from backend.services.infrastructure import handoff_service

    monkeypatch.setattr(handoff_service, "scratch_directory", lambda: str(tmp_path))
    socket_manager = MagicMock()

    def save_picture(action: str, payload: dict[str, Any]) -> None:
        """Stand in for the app: write the picture where the event asks."""
        assert action == "capture-window"
        Path(payload["path"]).write_bytes(_png_bytes(1280, 800))

    socket_manager.broadcast_ui_event_sync.side_effect = save_picture
    service = HandoffService(socket_manager=socket_manager)

    result = service.capture_window("planetarium.png", folder="scratch", timeout_seconds=2)

    assert result == {"path": str(tmp_path / "planetarium.png"), "width": 1280, "height": 800}


def test_capture_window_ignores_an_old_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A file left from before is not taken as the new picture."""
    from backend.services.infrastructure import handoff_service

    monkeypatch.setattr(handoff_service, "scratch_directory", lambda: str(tmp_path))
    (tmp_path / "old.png").write_bytes(_png_bytes(10, 10))
    service = HandoffService(socket_manager=MagicMock())

    with pytest.raises(ExternalServiceError, match="did not save"):
        service.capture_window("old", folder="scratch", timeout_seconds=0.3)


@pytest.mark.parametrize("name", ["../escape", "a/b", "", ".hidden", "x.jpg", "a b", "x" * 81])
def test_capture_window_refuses_bad_names(name: str) -> None:
    """Names with folders, other endings or odd characters are refused."""
    service = HandoffService(socket_manager=MagicMock())
    with pytest.raises(InvalidArgumentError):
        service.capture_window(name, folder="scratch", timeout_seconds=0.1)
    service._socket_manager.broadcast_ui_event_sync.assert_not_called()


def test_capture_window_refuses_other_folders() -> None:
    """Only the user guides' folder and the scratch folder are offered."""
    service = HandoffService(socket_manager=MagicMock())
    with pytest.raises(InvalidArgumentError, match="folder must be one of"):
        service.capture_window("shot", folder="/etc", timeout_seconds=0.1)


def test_capture_window_docs_folder_is_the_guides_assets() -> None:
    """The docs folder is the user guides' picture folder in this checkout."""
    from backend.services.infrastructure.handoff_service import _capture_folder

    folder = _capture_folder("docs")
    assert folder.parts[-4:] == ("documentation", "user_interface", "user_guides", "assets")
    assert folder.is_dir()


def test_capture_window_scratch_folder_follows_the_real_cache_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scratch follows the real cache home when one is named."""
    from astrometricslib.drivers import scratch_directory
    from backend.public_interface import REAL_CACHE_HOME_VARIABLE
    from backend.services.infrastructure.handoff_service import _capture_folder

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "world_cache"))
    monkeypatch.setenv(REAL_CACHE_HOME_VARIABLE, str(tmp_path / "real_cache"))
    assert _capture_folder("scratch") == tmp_path / "real_cache" / "astrometrics"
    assert (tmp_path / "real_cache" / "astrometrics").is_dir()

    monkeypatch.delenv(REAL_CACHE_HOME_VARIABLE)
    assert _capture_folder("scratch") == Path(scratch_directory())


def test_show_sends_the_target_star_and_field_of_view() -> None:
    """`show` sends the target, star and optional zoom to the windows."""
    mock_socket_mgr = MagicMock()
    service = HandoffService(socket_manager=mock_socket_mgr)

    service.show("Planetarium", target="M 13", fov_deg=15)
    service.show("Image Viewer")
    service.show("Image Processing", target="M 13", star="star-7")

    calls = mock_socket_mgr.broadcast_ui_event_sync.call_args_list
    assert calls[0].args == ("navigate-mode", {"mode": "Planetarium", "target": "M 13", "fov_deg": 15.0})
    assert calls[1].args == ("navigate-mode", {"mode": "Image Viewer", "target": None})
    assert calls[2].args == (
        "navigate-mode",
        {"mode": "Image Processing", "target": "M 13", "star": "star-7"},
    )


def test_show_refuses_an_unknown_view() -> None:
    """A view the app does not have is refused; nothing is sent."""
    mock_socket_mgr = MagicMock()
    service = HandoffService(socket_manager=mock_socket_mgr)

    with pytest.raises(InvalidArgumentError, match="view must be one of"):
        service.show("Nowhere")
    mock_socket_mgr.broadcast_ui_event_sync.assert_not_called()


@pytest.mark.parametrize("fov_deg", [0, -5, 181, True, "15"])
def test_show_refuses_a_bad_field_of_view(fov_deg: Any) -> None:
    """A zoom outside (0, 180] or not a number is refused; nothing is sent."""
    mock_socket_mgr = MagicMock()
    service = HandoffService(socket_manager=mock_socket_mgr)

    with pytest.raises(InvalidArgumentError):
        service.show("Planetarium", target="M 13", fov_deg=fov_deg)
    mock_socket_mgr.broadcast_ui_event_sync.assert_not_called()


def test_save_screenshot_copies_the_picture_to_the_path(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`save_screenshot` takes the picture in scratch, then copies it."""
    service = HandoffService(socket_manager=MagicMock())
    scratch_picture = tmp_path / "scratch.png"
    scratch_picture.write_bytes(b"png")
    asked: list[tuple[str, str]] = []

    def fake_capture(name: str, folder: str = "docs") -> dict[str, Any]:
        """Pretend the app saved the picture.

        Parameters
        ----------
        name : `str`
            The picture name asked for.
        folder : `str`, optional
            The folder asked for.

        Returns
        -------
        result : `dict`
            The saved path and size.
        """
        asked.append((name, folder))
        return {"path": str(scratch_picture), "width": 3, "height": 4}

    monkeypatch.setattr(service, "capture_window", fake_capture)

    kept = service.save_screenshot(str(tmp_path / "out" / "kept.png"))
    assert kept["path"] == str(tmp_path / "out" / "kept.png")
    assert (tmp_path / "out" / "kept.png").read_bytes() == b"png"
    assert asked[0][1] == "scratch"
    assert service.save_screenshot()["path"] == str(scratch_picture)
    with pytest.raises(InvalidArgumentError, match=r"\.png"):
        service.save_screenshot(str(tmp_path / "x.txt"))


def test_get_displays_gives_the_declared_names_in_order() -> None:
    """`get_displays` returns the names the backend declares."""
    from backend.public_interface import DISPLAYS

    service = HandoffService(socket_manager=MagicMock())
    assert service.get_displays() == list(DISPLAYS)
    assert "Image Processing" in service.get_displays()
