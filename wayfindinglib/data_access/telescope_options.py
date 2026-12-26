"""Purpose: Keep what the telescope's software was last seen to be set to.

Description: Ekos flips the mount at the meridian by its own option, not by
the app's setting. The app reads the option when the telescope answers
(`observation.execution.ekos_flip`) and keeps it here, so that a plan made with
the telescope off still shows the right time. It is one small file in the
wayfinding library.
"""

from __future__ import annotations

import functools
import json
import logging
import math
from dataclasses import asdict, dataclass
from pathlib import Path

__all__ = ["FlipOption", "read_flip_option", "write_flip_option"]

logger = logging.getLogger(__name__)

_FILE_NAME = "telescope_options.json"

_SIDEREAL_DEGREES_PER_MINUTE = 0.25
"""The sky's turn in one minute, as the telescope settings count it too."""


@dataclass(frozen=True)
class FlipOption:
    """How the telescope's software handles the meridian."""

    is_on: bool
    """Whether it changes the side of the mount at all."""
    offset_deg: float
    """How far past the meridian it does so."""

    @property
    def delay_min(self) -> float:
        """The minutes past the meridian."""
        return self.offset_deg / _SIDEREAL_DEGREES_PER_MINUTE


def read_flip_option(library: Path) -> FlipOption | None:
    """Read what was last seen.

    Parameters
    ----------
    library : `pathlib.Path`
        The wayfinding library's folder.

    Returns
    -------
    option : `FlipOption` or `None`
        `None` when it was never read from a telescope.
    """
    path = library / _FILE_NAME
    try:
        details = path.stat()
    except OSError:
        return None
    return _read(path, details.st_mtime_ns, details.st_ino)


@functools.lru_cache(maxsize=8)
def _read(path: Path, _changed_at: int, _file: int) -> FlipOption | None:
    """Read the file once for each time it was written.

    Returns
    -------
    option : `FlipOption` or `None`
        `None` when the file cannot be used.
    """
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))["meridian_flip"]
        option = FlipOption(is_on=bool(kept["is_on"]), offset_deg=float(kept["offset_deg"]))
    except OSError, ValueError, KeyError, TypeError:
        return None
    return option if math.isfinite(option.offset_deg) and option.offset_deg >= 0.0 else None


def write_flip_option(library: Path, option: FlipOption) -> None:
    """Keep what was seen now.

    Parameters
    ----------
    library : `pathlib.Path`
        The wayfinding library's folder.
    option : `FlipOption`
        The option.
    """
    path = library / _FILE_NAME
    partial = path.with_suffix(".part")
    try:
        partial.write_text(json.dumps({"meridian_flip": asdict(option)}), encoding="utf-8")
        partial.replace(path)
    except OSError as error:
        logger.warning("The telescope's meridian flip option could not be kept: %s", error)
