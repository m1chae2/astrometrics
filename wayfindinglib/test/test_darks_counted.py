"""Purpose: Test that darks taken tonight are counted for tonight.

Description: Real dark files are added to a library in the test's folder, and
counted as the planner counts them.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
from astropy.io import fits

from astrometricslib import AppConfiguration, Astrometrics
from astrometricslib.arguments import observing_night_id
from wayfindinglib import ExposureRequest
from wayfindinglib.shared.frame_sharing import TargetFrameReader

EVENING = datetime(2026, 12, 25, 20, 0).astimezone(UTC)
"""Eight in the evening, local time."""


def _dark(folder: Path, name: str, taken: datetime, exposure_s: float = 30.0, gain: int = 100) -> Path:
    """Write one dark file.

    Returns
    -------
    path : `pathlib.Path`
        The file.
    """
    hdu = fits.PrimaryHDU(np.zeros((8, 8), dtype=np.uint16))
    hdu.header["IMAGETYP"] = "Dark Frame"
    hdu.header["INSTRUME"] = "ZWO CCD ASI533MM Pro"
    hdu.header["EXPTIME"] = exposure_s
    hdu.header["GAIN"] = gain
    hdu.header["OFFSET"] = 10
    hdu.header["XBINNING"] = 1
    hdu.header["YBINNING"] = 1
    hdu.header["DATE-OBS"] = taken.strftime("%Y-%m-%dT%H:%M:%S")
    hdu.writeto(folder / name)
    return folder / name


def _row(**values: object) -> ExposureRequest:
    """Make a dark row of a plan.

    Returns
    -------
    row : `ExposureRequest`
        30 s at gain 100, offset 10 and bin 1, unless changed.
    """
    base = {"frame_type": "DARK", "exposure_s": 30.0, "count": 30, "gain": 100, "offset": 10, "binning": 1}
    return ExposureRequest(**{**base, **values})


def test_darks_of_the_night_count_and_older_ones_do_not(
    config_in_tmp_path: AppConfiguration, tmp_path: Path
) -> None:
    """After midnight is still tonight, and yesterday's darks are not."""
    astrometrics = Astrometrics(config_in_tmp_path)
    paths = [
        _dark(tmp_path, "evening.fits", EVENING),
        _dark(tmp_path, "after_midnight.fits", EVENING + timedelta(hours=6)),
        _dark(tmp_path, "yesterday.fits", EVENING - timedelta(days=1)),
        _dark(tmp_path, "longer.fits", EVENING, exposure_s=60.0),
        _dark(tmp_path, "other_gain.fits", EVENING, gain=0),
    ]
    astrometrics.calibration.frames.add(paths)
    night = observing_night_id(EVENING.timestamp())
    reader = TargetFrameReader(astrometrics)

    assert reader.calibration_taken(night, _row()) == 2
    assert reader.calibration_taken(night, _row(exposure_s=60.0)) == 1
    assert reader.calibration_taken(night, _row(gain=0)) == 1
    assert reader.calibration_taken(night, _row(offset=0)) == 0
    assert reader.calibration_taken(night, _row(binning=2)) == 0
