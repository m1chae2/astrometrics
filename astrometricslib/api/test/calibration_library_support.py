"""Purpose: A small calibration library on disk for the calibration tests.

Description: The frames are small synthetic darks, biases and flats of the
shipped ASI 533 profile, so the bias level (about 395 ADU at gain 0, offset
10) and the read noise (about 4.85 ADU) come from the example settings.
"""

from pathlib import Path

import numpy as np
from astropy.io import fits

from astrometricslib.api.calibration import CalibrationCatalog
from astrometricslib.foundation.config import AppConfiguration, _TomlSectionedConfig

CAMERA_HEADER_NAME = "ZWO CCD ASI533MM Pro"
CAMERA = "ZWO ASI 533MM Pro"
BIAS_LEVEL_ADU = 395.0
READ_NOISE_ADU = 4.85
VALUE_STEP = 4
FRAME_SHAPE = (150, 200)
FRAMES_PER_SET = 12

_EXAMPLE_CONFIG = Path(__file__).resolve().parents[2] / "astrometrics.config.example.toml"


def library_config(root: Path) -> AppConfiguration:
    """Build settings whose library and frames are under one folder.

    Parameters
    ----------
    root : `pathlib.Path`
        The folder.

    Returns
    -------
    config : `AppConfiguration`
        The settings.
    """
    parser = _TomlSectionedConfig()
    parser.read_string(_EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    parser.set("Image Library", "path", str(root / "library"))
    parser.set("Image Library", "frames_path", str(root / "frames"))
    config = AppConfiguration()
    config.app_config = parser
    (root / "library").mkdir(parents=True, exist_ok=True)
    return config


def write_calibration_frame(path: Path, seed: int, level: float, band: float = 0.0, **cards: object) -> str:
    """Write one dark or bias with noise and an optional bright band.

    Parameters
    ----------
    path : `pathlib.Path`
        File to write.
    seed : `int`
        Seed of the noise.
    level : `float`
        Mean level in ADU.
    band : `float`, optional
        ADU added to the top third of the frame, a light leak.
    **cards
        More header cards; an underscore in a name stands for a dash.

    Returns
    -------
    path : `str`
        The file.
    """
    noisy = level + np.random.default_rng(seed).normal(0.0, READ_NOISE_ADU, FRAME_SHAPE)
    noisy[: FRAME_SHAPE[0] // 3, :] += band
    header = fits.Header()
    header["INSTRUME"] = CAMERA_HEADER_NAME
    header["GAIN"] = 0
    header["OFFSET"] = 10
    for key, value in cards.items():
        header[key.replace("_", "-")] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    pixels = (np.round(noisy / VALUE_STEP) * VALUE_STEP).astype(np.uint16)
    fits.PrimaryHDU(pixels, header=header).writeto(path, overwrite=True)
    return str(path)


def write_dark(path: Path, seed: int, band: float = 0.0) -> str:
    """Write one 30 s dark at -10 C.

    Returns
    -------
    path : `str`
        The file.
    """
    return write_calibration_frame(
        path, seed, BIAS_LEVEL_ADU + 0.06, band, EXPTIME=30.0, CCD_TEMP=-10.0, IMAGETYP="Dark Frame"
    )


def write_bias(path: Path, seed: int) -> str:
    """Write one bias.

    Returns
    -------
    path : `str`
        The file.
    """
    return write_calibration_frame(path, seed, BIAS_LEVEL_ADU, EXPTIME=0.0, IMAGETYP="Bias Frame")


def write_flat(path: Path, seed: int, filter_name: str = "Luminance", level: float = 0.45) -> str:
    """Write a quiet 16-bit flat with the headers Ekos records.

    Parameters
    ----------
    path : `pathlib.Path`
        File to write.
    seed : `int`
        Seed of the noise.
    filter_name : `str`, optional
        The ``FILTER`` card.
    level : `float`, optional
        Mean brightness as a fraction of full scale.

    Returns
    -------
    path : `str`
        The file.
    """
    data = level * 65535.0 * (1.0 + 0.007 * np.random.default_rng(seed).standard_normal((64, 64)))
    header = fits.Header()
    header["INSTRUME"] = CAMERA_HEADER_NAME
    header["FILTER"] = filter_name
    header["GAIN"] = 0
    header["OFFSET"] = 10
    header["IMAGETYP"] = "Flat Frame"
    path.parent.mkdir(parents=True, exist_ok=True)
    fits.writeto(path, np.clip(data, 0, 65535).astype(np.uint16), header, overwrite=True)
    return str(path)


def flat_folder(root: Path, filter_folder: str = "L", telescope: str = "Scope") -> Path:
    """Give the library folder of the flats of one filter.

    Returns
    -------
    folder : `pathlib.Path`
        The folder, laid out telescope / camera / filter.
    """
    return root / "frames" / "flats" / telescope / CAMERA / filter_folder


def make_catalog(root: Path) -> CalibrationCatalog:
    """Make a catalog over a library folder. No frame is indexed yet.

    Returns
    -------
    catalog : `CalibrationCatalog`
        The catalog.
    """
    return CalibrationCatalog(library_config(root), None)


def files_on_disk(root: Path) -> dict[str, bytes]:
    """Read every FITS file below a folder, to prove that none changed.

    Returns
    -------
    files : `dict` [`str`, `bytes`]
        Each file's content by its path.
    """
    return {str(path): path.read_bytes() for path in root.rglob("*.fits")}
