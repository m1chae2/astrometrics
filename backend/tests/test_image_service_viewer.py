"""Purpose: Tests for the picture replies the app's viewer reads.

Description: The library draws a picture as bytes (`Visualization.render`).
`ImageService` turns them into the reply the viewer has always read: a data
URL under ``image_data`` and ``image_data``, the brightness range as ``min``
and ``max``, the file's FITS header cards and the automatic stretch. These
tests draw a small real FITS file through the library and check that shape.
"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib import Astrometrics
from backend.services.data.image_service import ImageService


def _service(library: Path) -> ImageService:
    """Build an image service whose library allows ``library``.

    Parameters
    ----------
    library : `Path`
        The library folder.

    Returns
    -------
    service : `ImageService`
        The service, over a real `Astrometrics`.
    """
    config = MagicMock()
    config.get_library_path.return_value = str(library)
    config.get_frames_path.return_value = str(library / "frames")
    target_service = SimpleNamespace(astrometrics=Astrometrics(), config=config)
    return ImageService(target_service)


def test_a_drawn_file_has_the_viewers_reply_shape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The reply holds a PNG data URL, the range, the header, the stretch."""
    from backend.services.data import image_service

    frame = tmp_path / "frame.fits"
    data = np.random.default_rng(1).normal(1000.0, 20.0, (60, 80)).astype(np.float32)
    header = fits.Header()
    header["OBJECT"] = "M 13"
    fits.PrimaryHDU(data, header=header).writeto(frame)
    monkeypatch.setattr(image_service, "resolve_allowed_image", lambda path, config: path)

    reply = _service(tmp_path).convert_fits(str(frame), maxdim=200)

    assert reply["image_data"].startswith("data:image/png;base64,")
    assert reply["image_data"] == reply["image_data"]
    assert reply["id"] == ""
    assert reply["min"] < reply["max"]
    assert reply["path"] == str(frame)
    assert {"key": "OBJECT", "value": "M 13", "comment": ""} in reply["headers"]
    assert set(reply["stretch_parameters"]) == {"black_point", "white_point", "midtones"}


def test_the_newest_frame_is_named_after_its_folder(tmp_path: Path) -> None:
    """The last-image panel names the picture after the frame's folder."""
    real = Astrometrics()
    astrometrics = SimpleNamespace(
        config=SimpleNamespace(
            get_frames_path=lambda: str(tmp_path), get_stacks_path=lambda: tmp_path / "stacks"
        ),
        visualization=real.visualization,
        targets=real.targets,
    )
    service = ImageService(SimpleNamespace(astrometrics=astrometrics, config=MagicMock()))
    assert service.get_last_image() is None

    frame = tmp_path / "M_13" / "light_001.fits"
    frame.parent.mkdir()
    fits.PrimaryHDU(np.ones((20, 30), dtype=np.float32) * np.arange(30)).writeto(frame)
    reply = service.get_last_image()
    assert reply["id"] == "M_13"
    assert reply["image_data"].startswith("data:image/png;base64,")

    # A frame the camera is still writing is a status, not a failed request.
    frame.write_bytes(b"SIMPLE")
    assert service.get_last_image() is None


def test_a_frame_moved_while_it_is_read_is_found_in_its_new_place(tmp_path: Path) -> None:
    """A download files the newest picture between the look and the read."""
    real = Astrometrics()
    copied = tmp_path / "copied" / "light_001.fits"
    filed = tmp_path / "M_81" / "light_001.fits"
    copied.parent.mkdir()
    filed.parent.mkdir()
    fits.PrimaryHDU(np.ones((20, 30), dtype=np.float32) * np.arange(30)).writeto(copied)

    def render(path: str, **options: object) -> object:
        """Move the frame to its place before the first read of it.

        Returns
        -------
        picture : `object`
            What the library draws.
        """
        if copied.exists():
            copied.rename(filed)
        return real.visualization.render(path, **options)

    astrometrics = SimpleNamespace(
        config=SimpleNamespace(
            get_frames_path=lambda: str(tmp_path), get_stacks_path=lambda: tmp_path / "stacks"
        ),
        visualization=SimpleNamespace(render=render),
        targets=real.targets,
    )
    service = ImageService(SimpleNamespace(astrometrics=astrometrics, config=MagicMock()))

    assert service.get_last_image()["id"] == "M_81"
