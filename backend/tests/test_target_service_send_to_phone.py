"""Unit tests for TargetService.send_to_phone.

The method checks the target's JPEG picture and then hands it to
`send_file_to_phone`. These tests replace that function, so nothing is sent.
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from astrometricslib import Target
from astrometricslib.exceptions import NotFoundError
from backend.services.data import target_service
from backend.services.data.target_service import TargetService


def _service_with(processed: str | None, stacked: str | None) -> TargetService:
    """Make a service whose one target has the given stack files.

    Parameters
    ----------
    processed : `str` or `None`
        The processed image path, or `None` for none.
    stacked : `str` or `None`
        The stacked FITS path, or `None` for none.

    Returns
    -------
    service : `TargetService`
        A service with a mocked library.
    """
    service = TargetService.__new__(TargetService)
    service.astrometrics = MagicMock()
    target = Target(id="M 57")
    target.stacking.processed_image = processed
    target.stacking.stacked_image = stacked
    service.astrometrics.targets.get.return_value = target
    return service


def test_send_to_phone_sends_the_stack_preview_not_the_processed_fits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The viewer's FITS is not sent. The JPEG beside the stack is."""
    stacked = tmp_path / "M_57_Stacked.fits"
    preview = tmp_path / "M_57_Stacked_preview.jpg"
    preview.write_bytes(b"jpeg")
    sent = MagicMock(return_value={"method": "gsconnect", "device": "Pixel 9"})
    monkeypatch.setattr(target_service, "send_file_to_phone", sent)

    result = _service_with(str(tmp_path / "M_57_Stacked_processed.fits"), str(stacked)).send_to_phone("M 57")

    sent.assert_called_once_with(str(preview))
    assert result == {"path": str(preview), "method": "gsconnect", "device": "Pixel 9"}


def test_send_to_phone_sends_a_processed_jpeg_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hand-attached JPEG is the processed image and is sent unchanged."""
    picture = tmp_path / "mine.jpeg"
    picture.write_bytes(b"jpeg")
    sent = MagicMock(return_value={"method": "gsconnect", "device": "Pixel 9"})
    monkeypatch.setattr(target_service, "send_file_to_phone", sent)

    _service_with(str(picture), None).send_to_phone("M 57")

    sent.assert_called_once_with(str(picture))


@pytest.mark.parametrize(
    ("processed", "stacked", "message"),
    [
        (None, None, "no stack"),
        (None, "/nowhere/M_57_Stacked.fits", "missing"),
    ],
)
def test_send_to_phone_refuses_a_picture_it_cannot_send(
    processed: str | None, stacked: str | None, message: str
) -> None:
    """No stack, or a missing JPEG, raises `NotFoundError`."""
    with pytest.raises(NotFoundError, match=message):
        _service_with(processed, stacked).send_to_phone("M 57")


def test_send_to_phone_sends_the_color_jpeg_for_the_color_picture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The color view sends the color JPEG beside the recorded FITS."""
    color_jpeg = tmp_path / "M_57_Stacked_color_preview.jpg"
    color_jpeg.write_bytes(b"jpeg")
    sent = MagicMock(return_value={"method": "gsconnect", "device": "Pixel 9"})
    monkeypatch.setattr(target_service, "send_file_to_phone", sent)
    service = _service_with(None, str(tmp_path / "M_57_Stacked.fits"))
    service.astrometrics.targets.get.return_value.stacking.color_preview_image = str(
        tmp_path / "M_57_Stacked_color_preview.fits"
    )

    result = service.send_to_phone("M 57", picture="color")

    sent.assert_called_once_with(str(color_jpeg))
    assert result["path"] == str(color_jpeg)


def test_send_to_phone_color_refuses_a_missing_color_jpeg(tmp_path: Path) -> None:
    """A recorded color picture with no JPEG on disk raises an error."""
    service = _service_with(None, str(tmp_path / "M_57_Stacked.fits"))
    service.astrometrics.targets.get.return_value.stacking.color_preview_image = str(
        tmp_path / "M_57_Stacked_color_preview.fits"
    )
    with pytest.raises(NotFoundError, match="color JPEG"):
        service.send_to_phone("M 57", picture="color")


def test_send_to_phone_color_refuses_a_target_with_no_color_picture() -> None:
    """A target with no color picture raises an error for color."""
    with pytest.raises(NotFoundError, match="no color picture"):
        _service_with(None, "/nowhere/M_57_Stacked.fits").send_to_phone("M 57", picture="color")


def test_send_to_phone_refuses_an_unknown_target() -> None:
    """A target that is not in the library raises `NotFoundError`."""
    service = TargetService.__new__(TargetService)
    service.astrometrics = MagicMock()
    service.astrometrics.targets.get.return_value = None

    with pytest.raises(NotFoundError, match="No target named"):
        service.send_to_phone("M 999")
