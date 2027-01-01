"""Purpose: A small calibration library the stacker's own rule can answer for.

Description: Tests of the planner and of the checklist describe their darks
and flats as sets. `stacker_match` writes those frames as tiny FITS files,
files them in a real `CalibrationLibrary` and asks the stacker's rule about
them, so no matching rule is repeated in a test.
"""

from collections.abc import Callable, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
from astropy.io import fits

from astrometricslib import CaptureSetting, FilterType
from astrometricslib._internal.drivers.batch_calibration import choose_for_settings
from astrometricslib._internal.drivers.calibration_library import CalibrationLibrary

__all__ = ["stacker_match"]


def _write(path: Path, found: Any) -> str:
    """Write one frame of a set.

    Returns
    -------
    path : `str`
        The file.
    """
    hdu = fits.PrimaryHDU(np.zeros((4, 4), dtype=np.float32))
    cards = {
        "INSTRUME": found.camera,
        "EXPTIME": getattr(found, "exposure_s", None),
        "GAIN": getattr(found, "gain", None),
        "OFFSET": getattr(found, "offset", None),
        "CCD-TEMP": getattr(found, "sensor_temperature_c", None),
        "FILTER": getattr(found, "filter", None),
    }
    for name, value in cards.items():
        if value is not None:
            hdu.header[name] = float(value) if name in ("GAIN", "OFFSET") else value
    hdu.writeto(path)
    return str(path)


def _cover(selection: Any) -> SimpleNamespace:
    """Word one selection of the stacker as `calibration.match` does.

    Returns
    -------
    cover : `~types.SimpleNamespace`
        ``count``, ``problem`` and ``fallbacks``.
    """
    count = len(selection.frames)
    problem = "; ".join(selection.blocking_flags) or ("" if count else "none")
    return SimpleNamespace(count=count, problem=problem, fallbacks=[] if problem else list(selection.flags))


def _ask(library: CalibrationLibrary, setting: CaptureSetting) -> SimpleNamespace:
    """Ask the stacker's rule about one planned setting.

    Returns
    -------
    match : `~types.SimpleNamespace`
        ``dark`` and ``flat``.
    """
    name = setting.filter_name or "NONE"
    chosen = choose_for_settings(
        library,
        camera=setting.camera,
        telescope=setting.telescope,
        filter_type=FilterType[name] if name in FilterType.__members__ else name,
        gain=setting.gain,
        offset=setting.offset,
        exposure_s=setting.exposure_s or 0.0,
        temperature_c=setting.temperature_c,
        binning=f"{setting.binning or 1}x{setting.binning or 1}",
        light_label="the planned pictures",
        note_dark_marks=False,
    )
    return SimpleNamespace(dark=_cover(chosen.dark), flat=_cover(chosen.flat))


def stacker_match(
    folder: Path, darks: Sequence[Any], flats: Sequence[Any], telescope: str = "Scope"
) -> Callable[[list[CaptureSetting]], list[Any]]:
    """Build `calibration.match` over the described sets.

    Parameters
    ----------
    folder : `pathlib.Path`
        An empty folder for the frames.
    darks, flats : `~collections.abc.Sequence`
        Sets with ``camera``, ``frame_count``, ``gain``, ``offset``,
        ``exposure_s``, ``sensor_temperature_c`` and ``filter``.
    telescope : `str`, optional
        The telescope of the flats.

    Returns
    -------
    match : callable
        Takes capture settings and gives the stacker's choice for each.
    """
    app_config = SimpleNamespace(
        get_library_file_path=lambda name: str(folder / name),
        get_minimum_calibration_frames=lambda: 3,
    )
    library = CalibrationLibrary(app_config=app_config)
    for kind, sets in (("dark", darks), ("flat", flats)):
        for number, found in enumerate(sets):
            for index in range(found.frame_count):
                path = _write(folder / f"{kind}_{number}_{index}.fits", found)
                if kind == "dark":
                    library.add_dark_frame(path)
                else:
                    library.add_flat_frame(path, telescope=telescope)
    return lambda settings: [_ask(library, setting) for setting in settings]
