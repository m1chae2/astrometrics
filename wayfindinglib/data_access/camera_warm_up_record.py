"""Purpose: Keep what a warm-up of the camera set, until it is put back.

Description: A warm-up changes the ramp slope of the camera's driver, which
the driver saves on the telescope computer. If the app closes meanwhile, the
slope would stay for the next night's cooling. So the app notes what it set in
a small file in its data folder, and puts it back at the camera's next
connection. The file is not part of the picture library.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

__all__ = ["RECORD_NAME", "CameraWarmUpRecord", "forget_record", "read_record", "write_record"]

RECORD_NAME = "camera_warm_up.json"
"""The name of the file."""


@dataclass
class CameraWarmUpRecord:
    """What a warm-up set, and what was there before."""

    device: str
    """The camera."""
    target_c: float
    """The temperature the warm-up goes to."""
    setpoint_c: float
    """The temperature it sent last."""
    slope_before: float | None = None
    """The driver's ramp slope before the warm-up. `None` without a ramp."""
    slope_set: float | None = None
    """The ramp slope the app set last."""
    is_warming: bool = True
    """Cleared once the warming ended while the app ran, so that the cooler is
    not switched off later."""


def read_record(folder: Path) -> CameraWarmUpRecord | None:
    """Read the kept record.

    Parameters
    ----------
    folder : `pathlib.Path`
        The app's data folder.

    Returns
    -------
    record : `CameraWarmUpRecord` or `None`
        `None` when there is none or it cannot be read.
    """
    try:
        return CameraWarmUpRecord(**json.loads((folder / RECORD_NAME).read_text(encoding="utf-8")))
    except OSError, ValueError, TypeError:
        return None


def write_record(folder: Path, record: CameraWarmUpRecord) -> None:
    """Keep a record. The file appears whole or not at all.

    Parameters
    ----------
    folder : `pathlib.Path`
        The app's data folder.
    record : `CameraWarmUpRecord`
        What to keep.

    Notes
    -----
    Raises `OSError` if it cannot be written.
    """
    partial = folder / f"{RECORD_NAME}.part"
    partial.write_text(json.dumps(asdict(record)), encoding="utf-8")
    partial.replace(folder / RECORD_NAME)


def forget_record(folder: Path) -> None:
    """Remove the record, once nothing is left to put back.

    Parameters
    ----------
    folder : `pathlib.Path`
        The app's data folder.

    Notes
    -----
    Raises `OSError` if it is there and cannot be removed.
    """
    (folder / RECORD_NAME).unlink(missing_ok=True)
