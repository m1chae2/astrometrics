"""Purpose: Keep what the telescope's software was last seen to be set to.

Description: Ekos flips the mount at the meridian by its own option, not by
the app's setting, and only the filter wheel knows what is in it. The app
reads both when the telescope answers and keeps them here, so that a plan made
with the telescope off is still right. It is one small file in the wayfinding
library. Until the wheel has been read once, the list typed in the settings
stands for it; this module is the one place of this library that reads it.
"""

from __future__ import annotations

import functools
import json
import logging
import math
from dataclasses import asdict, dataclass
from pathlib import Path

from astrometricslib import AppConfiguration, FilterType

__all__ = [
    "FlipOption",
    "available_filters",
    "filter_of_slot",
    "read_flip_option",
    "read_wheel_names",
    "typed_filter_names",
    "write_flip_option",
    "write_wheel_names",
]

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
    _write(library, "meridian_flip", asdict(option))


def _write(library: Path, key: str, value: object) -> None:
    """Keep one value of the file, and leave the others as they are."""
    path = library / _FILE_NAME
    partial = path.with_suffix(".part")
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        kept = {}
    try:
        partial.write_text(json.dumps({**kept, key: value}), encoding="utf-8")
        partial.replace(path)
    except OSError as error:
        logger.warning("What the telescope said could not be kept: %s", error)


def read_wheel_names(library: Path) -> list[str] | None:
    """Read the filter wheel's slot names as last read from it.

    Parameters
    ----------
    library : `pathlib.Path`
        The wayfinding library's folder.

    Returns
    -------
    names : `list` [`str`] or `None`
        One name for each slot, or `None` when the wheel was never read.
    """
    try:
        names = json.loads((library / _FILE_NAME).read_text(encoding="utf-8"))["filter_wheel"]
    except OSError, ValueError, KeyError, TypeError:
        return None
    return [str(name) for name in names] if isinstance(names, list) and names else None


def write_wheel_names(library: Path, names: list[str]) -> None:
    """Keep the filter wheel's slot names. An empty list changes nothing.

    Parameters
    ----------
    library : `pathlib.Path`
        The wayfinding library's folder.
    names : `list` [`str`]
        One name for each slot.
    """
    if names and names != read_wheel_names(library):
        unknown = [name for name in names if filter_of_slot(name) is None]
        logger.info(
            "The filter wheel holds: %s%s",
            ", ".join(names),
            f" (the app does not know {', '.join(unknown)})" if unknown else "",
        )
        _write(library, "filter_wheel", list(names))


def typed_filter_names(config: AppConfiguration) -> list[str]:
    """Read the filter list typed in the settings. It is never written.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings.

    Returns
    -------
    names : `list` [`str`]
        The names, without blanks.
    """
    text = config.app_config.get("Observatory.Filters", "available", fallback="")
    return [name.strip() for name in str(text).split(",") if name.strip()]


_EMPTY_SLOTS = ("", "none", "clear", "empty")
"""What a slot without a filter is called."""


def filter_of_slot(name: str) -> FilterType | None:
    """Say which filter a slot's name means.

    Parameters
    ----------
    name : `str`
        The wheel's name for the slot, or a name typed in the settings.

    Returns
    -------
    filter_type : `FilterType` or `None`
        `FilterType.NONE` for a slot without a filter, never Luminance.
        `None` for a name the app does not know.
    """
    wanted = name.strip().casefold()
    if wanted in _EMPTY_SLOTS:
        return FilterType.NONE
    extra = {
        "lum": FilterType.L,
        "h_alpha": FilterType.Ha,
        "h-alpha": FilterType.Ha,
        "halpha": FilterType.Ha,
        "spectroscopy": FilterType.SPEC,
        "sa200": FilterType.SPEC,
    }
    known = {**{member.value.casefold(): member for member in FilterType}, **extra}
    known.update({key.casefold(): member for key, member in FilterType.__members__.items()})
    # A color has two spellings in `FilterType`; the short one is used on a
    # frame and in a plan.
    known.update({"red": FilterType.R, "green": FilterType.G, "blue": FilterType.B})
    return known.get(wanted)


def available_filters(library: Path, config: AppConfiguration) -> list[FilterType]:
    """List the filters the telescope has.

    Parameters
    ----------
    library : `pathlib.Path`
        The wayfinding library's folder.
    config : `AppConfiguration`
        The settings, for the typed list.

    Returns
    -------
    filters : `list` [`FilterType`]
        Those of the wheel as last read, or of the typed list until it has
        been read. Empty slots and unknown names are left out.
    """
    names = read_wheel_names(library) or typed_filter_names(config)
    found = (filter_of_slot(name) for name in names)
    return list(dict.fromkeys(item for item in found if item not in (None, FilterType.NONE)))
