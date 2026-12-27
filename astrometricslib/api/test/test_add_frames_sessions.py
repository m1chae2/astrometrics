"""Purpose: Test adding frames and listing sessions.

Description: `TargetCatalog.add_frames` and `calibration.frames.add`
sort new FITS files into the library and return where they went. `sessions`
groups a target's frames by night.
"""

from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
from astropy.io import fits

from astrometricslib.api.calibration import CalibrationCatalog
from astrometricslib.api.targets import TargetCatalog
from astrometricslib.foundation.config import AppConfiguration, _TomlSectionedConfig
from astrometricslib.models.target import Target

_EXAMPLE_CONFIG = Path(__file__).resolve().parents[2] / "astrometrics.config.example.toml"


def _library_config(frames_root: Path) -> AppConfiguration:
    """Build a configuration whose frames folder is under ``frames_root``.

    Parameters
    ----------
    frames_root : `pathlib.Path`
        The folder to hold the library.

    Returns
    -------
    config : `AppConfiguration`
        The configuration.
    """
    parser = _TomlSectionedConfig()
    parser.read_string(_EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    parser.set("Image Library", "path", str(frames_root))
    config = AppConfiguration()
    config.app_config = parser
    return config


def _write_frame(path: Path, frame_type: str) -> str:
    """Write a tiny FITS file with a frame type in its header.

    Parameters
    ----------
    path : `pathlib.Path`
        Where to write it.
    frame_type : `str`
        The ``FRAME`` header value, such as ``"Light"`` or ``"Dark"``.

    Returns
    -------
    path : `str`
        The file path.
    """
    header = fits.Header()
    header["FRAME"] = frame_type
    header["INSTRUME"] = "ZWO CCD ASI533MM Pro"
    header["GAIN"] = 100.0
    header["EXPTIME"] = 30.0
    fits.PrimaryHDU(np.zeros((4, 4), dtype=np.uint16), header=header).writeto(path)
    return str(path)


def test_target_frames_add_moves_lights_under_the_target(tmp_path: Path) -> None:
    """A light file from outside the library is moved, indexed and returned."""
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    light = _write_frame(incoming / "light.fits", "Light")
    storage = MagicMock()
    target = Target(id="M31")
    storage.get.return_value = [target]
    del storage.merge_and_record
    catalog = TargetCatalog(_library_config(tmp_path / "library"), storage)

    added = catalog.frames.add(target, [light])

    assert len(added) == 1
    assert Path(added[0].path).exists()
    assert not Path(light).exists()
    assert "lights" in Path(added[0].path).parts
    assert "M31" in Path(added[0].path).parts
    assert [frame.path for frame in target.frames] == [added[0].path]


def test_calibration_frames_add_leaves_lights_and_moves_and_indexes_darks(tmp_path: Path) -> None:
    """A folder with a light and a dark moves only the dark, and indexes it."""
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    light = _write_frame(incoming / "light.fits", "Light")
    _write_frame(incoming / "dark.fits", "Dark")
    catalog = CalibrationCatalog(_library_config(tmp_path / "library"), MagicMock())

    added = catalog.frames.add([str(incoming)])

    assert [frame.kind for frame in added] == ["dark"]
    assert "darks" in Path(added[0].path).parts
    assert Path(light).exists()


def test_target_frames_add_indexes_a_sorted_frame_where_it_is(tmp_path: Path) -> None:
    """A light frame already in its camera folder is indexed, not moved."""
    folder = tmp_path / "library" / "frames" / "lights" / "M31" / "Scope" / "Camera"
    folder.mkdir(parents=True)
    light = _write_frame(folder / "light.fits", "Light")
    target = Target(id="M31")
    storage = MagicMock()
    storage.get.return_value = [target]
    del storage.merge_and_record
    config = _library_config(tmp_path / "library")
    config.get_frames_path = lambda: tmp_path / "library" / "frames"
    catalog = TargetCatalog(config, storage)

    added = catalog.frames.add(target, [light])

    assert [frame.path for frame in added] == [light]
    assert Path(light).exists()


def test_adding_a_targets_folder_never_moves_the_filed_frames(tmp_path: Path) -> None:
    """Old frames of another telescope stay; a newly copied one is filed."""
    config = _library_config(tmp_path / "library")
    library = Path(config.get_frames_path())
    folder = library / "lights" / "NGC 1499"
    old = folder / "Nikkor 300mm" / "Nikon D5300" / "old.fits"
    copied = folder / "Light" / "Luminance" / "new.fits"
    for path in (old, copied):
        path.parent.mkdir(parents=True)
        _write_frame(path, "Light")
    before = old.read_bytes()
    storage = MagicMock()
    target = Target(id="NGC 1499")
    storage.get.return_value = [target]
    del storage.merge_and_record
    catalog = TargetCatalog(config, storage)

    added = catalog.frames.add(target, [folder])

    assert old.read_bytes() == before
    assert not copied.exists()
    paths = {Path(frame.path) for frame in added}
    assert old in paths and len(paths) == 2


def test_a_frame_is_not_filed_under_a_telescope_of_another_focal_length(tmp_path: Path) -> None:
    """The header's focal length decides against the default telescope."""
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    light = _write_frame(incoming / "light.fits", "Light")
    fits.setval(light, "FOCALLEN", value=1234.0)
    storage = MagicMock()
    target = Target(id="M31")
    storage.get.return_value = [target]
    del storage.merge_and_record
    catalog = TargetCatalog(_library_config(tmp_path / "library"), storage)

    added = catalog.frames.add(target, [light])

    assert "1234 mm" in Path(added[0].path).parts


def test_a_light_frame_never_overwrites_another_of_the_same_name(tmp_path: Path) -> None:
    """The second stays where it was."""
    storage = MagicMock()
    target = Target(id="M31")
    storage.get.return_value = [target]
    del storage.merge_and_record
    catalog = TargetCatalog(_library_config(tmp_path / "library"), storage)
    lights = []
    for folder, exposure in (("first", 30.0), ("second", 60.0)):
        (tmp_path / folder).mkdir()
        lights.append(_write_frame(tmp_path / folder / "light.fits", "Light"))
        fits.setval(lights[-1], "EXPTIME", value=exposure)
    filed = Path(catalog.frames.add(target, [lights[0]])[0].path)
    before = filed.read_bytes()

    catalog.frames.add(target, [lights[1]])

    assert filed.read_bytes() == before
    assert Path(lights[1]).exists()
