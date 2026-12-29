"""Unit tests for TargetService.send_to_phone.

The method finds the JPEG beside a chosen stretched FITS picture and then
hands it to `send_file_to_phone`. These tests replace that function, so
nothing is sent.
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from astrometricslib.exceptions import InvalidArgumentError, NotFoundError
from backend.services.data import target_service
from backend.services.data.target_service import TargetService

PHONE_REPLY = {"method": "gsconnect", "device": "Pixel 9"}


def _service(library: Path, newest_picture: str | None = None) -> TargetService:
    """Make a service whose library folder is ``library``.

    Parameters
    ----------
    library : `Path`
        The folder the service may read pictures from.
    newest_picture : `str` or `None`
        The path ``list_pictures`` gives first, or `None` for no pictures.

    Returns
    -------
    service : `TargetService`
        A service with a mocked library and a mocked image service.
    """
    service = TargetService.__new__(TargetService)
    service.astrometrics = MagicMock()
    service.config = MagicMock()
    service.config.get_library_path.return_value = str(library)
    service.image_service = MagicMock()
    service.image_service.list_pictures.return_value = (
        [] if newest_picture is None else [{"path": newest_picture}]
    )
    return service


def _sent(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Replace the phone send with a mock.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        The test's monkeypatch.

    Returns
    -------
    sent : `MagicMock`
        The mock that stands in for `send_file_to_phone`.
    """
    sent = MagicMock(return_value=PHONE_REPLY["device"])
    monkeypatch.setattr(target_service, "send_file_to_phone", sent)
    return sent


def test_send_to_phone_sends_the_preview_beside_the_processed_picture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The processed FITS picture sends ``<stack>_preview.jpg``."""
    preview = tmp_path / "M_57_Stacked_preview.jpg"
    preview.write_bytes(b"jpeg")
    sent = _sent(monkeypatch)

    result = _service(tmp_path).send_to_phone("M 57", str(tmp_path / "M_57_Stacked_processed.fits"))

    sent.assert_called_once_with(str(preview))
    assert result == {"path": str(preview), **PHONE_REPLY}


def test_send_to_phone_sends_the_color_jpeg_for_the_color_picture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The color FITS picture sends ``<stack>_color_preview.jpg``."""
    color_jpeg = tmp_path / "M_57_Stacked_color_preview.jpg"
    color_jpeg.write_bytes(b"jpeg")
    sent = _sent(monkeypatch)

    result = _service(tmp_path).send_to_phone("M 57", str(tmp_path / "M_57_Stacked_color_preview.fits"))

    sent.assert_called_once_with(str(color_jpeg))
    assert result["path"] == str(color_jpeg)


def test_send_to_phone_without_a_picture_sends_the_newest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No path given: the target's newest picture is used."""
    preview = tmp_path / "M_57_Stacked_preview.jpg"
    preview.write_bytes(b"jpeg")
    sent = _sent(monkeypatch)

    _service(tmp_path, str(tmp_path / "M_57_Stacked_processed.fits")).send_to_phone("M 57")

    sent.assert_called_once_with(str(preview))


def test_send_to_phone_refuses_a_missing_jpeg(tmp_path: Path) -> None:
    """A picture whose JPEG is not on disk raises `NotFoundError`."""
    with pytest.raises(NotFoundError, match="missing"):
        _service(tmp_path).send_to_phone("M 57", str(tmp_path / "M_57_Stacked_color_preview.fits"))


def test_send_to_phone_refuses_a_target_with_no_picture(tmp_path: Path) -> None:
    """With no path given and no picture, `NotFoundError` is raised."""
    with pytest.raises(NotFoundError, match="no picture"):
        _service(tmp_path).send_to_phone("M 57")


def test_send_to_phone_refuses_a_path_outside_the_library(tmp_path: Path) -> None:
    """A picture outside the library folders is refused."""
    library = tmp_path / "library"
    library.mkdir()
    outside = tmp_path / "elsewhere" / "M_57_Stacked_processed.fits"
    with pytest.raises(InvalidArgumentError):
        _service(library).send_to_phone("M 57", str(outside))


def test_send_to_phone_refuses_a_file_that_is_not_a_picture(tmp_path: Path) -> None:
    """Only a processed or color FITS picture has a JPEG to send."""
    with pytest.raises(InvalidArgumentError, match="processed or color"):
        _service(tmp_path).send_to_phone("M 57", str(tmp_path / "M_57_Stacked.fits"))


def test_send_to_phone_refuses_an_unknown_target() -> None:
    """A target that is not in the library raises `NotFoundError`."""
    service = TargetService.__new__(TargetService)
    service.astrometrics = MagicMock()
    service.astrometrics.targets.get.return_value = None

    with pytest.raises(NotFoundError, match="No target named"):
        service.send_to_phone("M 999")
