"""Purpose: Say which filters you can plan with.

Description: The filter wheel is asked through the library, which gives the
names it read last when the wheel cannot be reached. Before the wheel has been
read once, the list typed in the settings is used, as before. Nothing is
written here.
"""

import logging
from typing import Any

from astrometricslib import FilterType, FrameRecord
from astrometricslib.exceptions import AstrometricsError

logger = logging.getLogger(__name__)

EMPTY_SLOTS = ("", "none", "clear", "empty")
"""What a slot without a filter is called. It is never Luminance."""


class FilterService:
    """Read the filters of the telescope's wheel."""

    def __init__(self, observatory_api: Any, config: Any) -> None:
        """Keep what the lists are read from.

        Parameters
        ----------
        observatory_api : `Any`
            The Wayfinder's `observatory`.
        config : `Any`
            The settings.
        """
        self._observatory = observatory_api
        self._config = config

    def _slot_names(self) -> list[str]:
        """Give the names of the wheel's slots.

        Returns
        -------
        names : `list` [`str`]
            One name for each slot, or the typed names.
        """
        try:
            imaging = self._observatory.get_status(parts=["imaging"]).imaging
            names = None if imaging is None else imaging.filter_names
        except (AstrometricsError, OSError, RuntimeError) as error:
            logger.debug("The filter wheel could not be asked: %s", error)
            names = None
        if names:
            return list(names)
        typed = self._config.app_config.get("Observatory.Filters", "available", fallback="")
        return [name.strip() for name in str(typed).split(",") if name.strip()]

    def get_available_filters(self) -> list[FilterType]:
        """List the filters you can plan with.

        Returns
        -------
        filters : `list` [`FilterType`]
            The known filters, in slot order. Empty slots and names the app
            does not know are left out.
        """
        found = (_filter_of(name) for name in self._slot_names())
        return list(dict.fromkeys(item for item in found if item not in (None, FilterType.NONE)))


def _filter_of(name: str) -> FilterType | None:
    """Say which filter a slot's name means.

    Returns
    -------
    filter_type : `FilterType` or `None`
        `FilterType.NONE` for an empty slot, `None` for an unknown name.
    """
    wanted = name.strip().casefold()
    if wanted in EMPTY_SLOTS:
        return FilterType.NONE
    # A color has two spellings in `FilterType`; frames and plans use the
    # short one.
    colors = {"red": FilterType.R, "green": FilterType.G, "blue": FilterType.B}
    if wanted in colors:
        return colors[wanted]
    for short_name, member in FilterType.__members__.items():
        if wanted == short_name.casefold():
            return member
    for member in FilterType:
        if wanted == member.value.casefold():
            return member
    try:
        return FrameRecord(path="", capture={"filter": name.strip()}).capture.filter
    except ValueError:
        return None
