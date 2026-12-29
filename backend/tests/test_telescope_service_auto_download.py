"""Purpose: Check the telescope poll feeds the automatic download service.

Description: `TelescopeService.poll`, which only the background loop calls,
passes the camera status and the target name on, and works the same with no
service attached. A plain status read starts no download.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

from backend.services.observatory.telescope_service import TelescopeService


def _service(auto_download: object | None) -> TelescopeService:
    """Build a telescope service over a fake Wayfinder.

    Returns
    -------
    service : `TelescopeService`
        The service under test.
    """
    wayfinder = MagicMock()
    wayfinder.observatory.get_status.return_value.mount = SimpleNamespace(
        ra_deg=None,
        dec_deg=None,
        altitude_deg=None,
        azimuth_deg=None,
        last_alignment_at=None,
        model_dump=lambda **_: {"target_name": "M 31"},
    )
    wayfinder.observatory.get_status.return_value.imaging.camera_status = "Idle"
    return TelescopeService(wayfinder=wayfinder, auto_download_service=auto_download)


def test_status_is_passed_to_the_auto_download_service() -> None:
    """The camera status and the target reach the service."""
    auto_download = MagicMock()
    service = _service(auto_download)
    service.get_status()
    auto_download.on_camera_status.assert_not_called()
    service.poll()
    auto_download.on_camera_status.assert_called_once_with("Idle", "M 31")


def test_status_works_without_the_service() -> None:
    """No service means the feature is off and the status is still built."""
    assert _service(None).poll()["camera_status"] == "Idle"


def test_darks_are_no_target_but_still_download() -> None:
    """The camera keeps "Darks" after the last dark; only downloads use it."""
    auto_download = MagicMock()
    service = _service(auto_download)
    mount = service.wayfinder.observatory.get_status.return_value.mount
    mount.model_dump = lambda **_: {"target_name": "Darks"}

    status = service.poll()

    assert status["target_name"] is None
    assert status["frame_copy"]["target_id"] is None
    auto_download.on_camera_status.assert_called_once_with("Idle", "Dark")


def test_no_target_is_shown_while_the_session_takes_darks() -> None:
    """The mount's position names no target during the darks."""
    auto_download = MagicMock()
    service = _service(auto_download)
    service.set_download_folder(lambda: "Dark")
    service._infer_target_at_coordinates = lambda ra, dec: "M 13"

    assert service.poll()["target_name"] is None
    mount = service.wayfinder.observatory.get_status.return_value.mount
    mount.model_dump = lambda **_: {"target_name": "Darks"}
    assert service.poll()["target_name"] is None
    auto_download.on_camera_status.assert_called_with("Idle", "Dark")
