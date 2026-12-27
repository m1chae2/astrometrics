"""Purpose: Measure a raw frame once and give the same result afterwards.

Description: `kept_raw_frame_measurement` is `measure_raw_frame` with a
memory (`FrameCheckStore`). The live check and the stacker's set-aside step
both use it. A kept result is used only when the file is unchanged and it
was made by the present method (`raw_frame_method`) with the present
saturation level of its camera; otherwise the frame is read again.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from astrometricslib._internal.drivers.frame_check_store import DATABASE_NAME, FrameCheckStore, file_key
from astrometricslib.foundation.config import get_configuration
from astrometricslib.pipelines.shared.quality import raw_frame_check
from astrometricslib.pipelines.shared.quality.saturation import resolve_saturation_threshold

__all__ = ["frame_check_store", "kept_raw_frame_measurement"]


def frame_check_store(configuration: Any = None) -> FrameCheckStore:
    """Give the library's store of kept measurements.

    Parameters
    ----------
    configuration : `AppConfiguration`, optional
        The configuration naming the library folder. The process's own when
        left out.

    Returns
    -------
    store : `FrameCheckStore`
        The store.
    """
    configuration = configuration or get_configuration()
    return FrameCheckStore(str(configuration.get_library_file_path(DATABASE_NAME)))


def kept_raw_frame_measurement(
    path: str, measure: Callable[[str], dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Give a frame's raw measurement, reading its pixels only when needed.

    Parameters
    ----------
    path : `str`
        The frame file.
    measure : callable, optional
        Reads the pixels. `raw_frame_check.measure_raw_frame` when left out.

    Returns
    -------
    measurement : `dict`
        What `measure_raw_frame` gives, ``_stars`` included, with ``path``
        set to `path`. The caller may change it.
    """
    measure = measure or raw_frame_check.measure_raw_frame
    try:
        key = file_key(path)
    except OSError:
        # The reader reports the missing file in its own words.
        return measure(path)
    store = frame_check_store()
    method = raw_frame_check.raw_frame_method()
    kept = store.read(key)
    if kept is not None and kept[0] == method:
        measurement = kept[1]
        threshold, _source = resolve_saturation_threshold(measurement.get("camera"))
        kept_level = measurement.get("saturation_threshold_adu")
        if kept_level is not None and math.isclose(kept_level, threshold, rel_tol=0.0, abs_tol=0.0):
            measurement["path"] = path
            return measurement
    measurement = measure(path)
    store.write(key, method, measurement)
    return measurement
