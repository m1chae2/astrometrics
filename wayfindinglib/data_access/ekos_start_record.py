"""Purpose: Keep what the app did for one start of the telescope's software.

Description: The app connects the devices once for each start of KStars, and
never undoes a disconnect of yours. To keep that true after a restart of the
app, it notes it in a small file in the app's data folder. The file is not
part of the picture library. Another start of KStars begins a new record.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

__all__ = ["RECORD_NAME", "EkosStartRecord", "read_record", "write_record"]

RECORD_NAME = "ekos_start.json"
"""The name of the file."""


@dataclass
class EkosStartRecord:
    """What the app did and saw during one start of KStars."""

    kstars: str = ""
    """The id of that start of KStars."""
    devices_done: bool = False
    """Set once the devices were connected, by this app or by hand."""
    tries: int = 0
    """How often this app tried to connect the devices, waits for the clock
    included."""
    started: bool = False
    """Set once this app sent a command to connect them."""
    clock_off: bool = False
    """Set while the last try waited for the telescope computer's clock."""
    next_try_s: float = 0.0
    """The earliest time for the next try, in seconds since 1970."""
    status_after_try: int | None = None
    """What Ekos said of itself after the last failed try."""
    left_alone: bool = False
    """Set once someone stopped Ekos after a try of this app."""
    missing: list[str] = field(default_factory=list)
    """The devices that did not connect at the last try."""
    guider_wanted: bool = False
    """Set while PHD2's camera and mount are still to be connected."""
    guider_tries: int = 0
    """How often this app tried to connect them."""
    guider_next_try_s: float = 0.0
    """The earliest time for the next try, in seconds since 1970."""


def read_record(folder: Path, kstars: str) -> EkosStartRecord:
    """Read the record of one start of KStars.

    Parameters
    ----------
    folder : `pathlib.Path`
        The app's data folder.
    kstars : `str`
        The id of the present start of KStars.

    Returns
    -------
    record : `EkosStartRecord`
        The kept one, or an empty one for this start when there is none, it
        is of another start, or it cannot be read.
    """
    try:
        kept = json.loads((folder / RECORD_NAME).read_text(encoding="utf-8"))
        if kept["kstars"] == kstars:
            return EkosStartRecord(**kept)
    except OSError, ValueError, TypeError, KeyError:
        pass
    return EkosStartRecord(kstars=kstars)


def write_record(folder: Path, record: EkosStartRecord) -> None:
    """Keep a record. The file appears whole or not at all.

    Parameters
    ----------
    folder : `pathlib.Path`
        The app's data folder.
    record : `EkosStartRecord`
        What to keep.

    Notes
    -----
    Raises `OSError` if it cannot be written. The caller must then send no
    command, because the app could not tell afterwards that it had sent one.
    """
    partial = folder / f"{RECORD_NAME}.part"
    partial.write_text(json.dumps(asdict(record)), encoding="utf-8")
    partial.replace(folder / RECORD_NAME)
