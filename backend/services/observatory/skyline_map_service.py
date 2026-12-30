"""Purpose: Give the map of the sky that trees and houses leave open.

Description: ``scripts/skyline_scan.py --map`` looks at one spot of the sky
after another and rewrites ``skyline/skyline_map.json`` in the user's data
folder after each one. This service reads that file, adds the stored keep-out
zones, the telescope's minimum altitude and where good pictures were taken
(`picture_sky`), and has `sky_map` decide every cell of the sky for the
Planetarium. It tells the apps when the file changed.

Only pictures taken from the same spot count. The spot is set up from the
evening before the map's first reading, or from the date ``spot_since`` in
``skyline_map_spot.json`` beside the map, if that file is there.

The file holds only the spots looked at so far. While a scan runs, the spots
still to come and the one being looked at now are worked out from the order
the script goes in (`scan_order`; a test compares it with the script's).
Nothing here writes a file or reaches the telescope.
"""

import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import AstrometricsError
from backend.rpc_answers import HorizonZoneAnswer, SkyCell, SkylineMapAnswer, SkylinePlace, SkylineSpot
from backend.services.observatory.picture_sky import PictureSky
from backend.services.observatory.sky_map import Reading, cell_of, reading_of, sky_map

__all__ = ["SkylineMapService", "scan_order"]

logger = logging.getLogger(__name__)

SCAN_QUIET_S = 120.0
"""A map written longer ago than this belongs to no running scan. A spot takes
under half a minute, and the longest slew the script waits for is 90 s."""

AZIMUTH_STEP_DEG, FINE_AZIMUTH_STEP_DEG = 10, 5
"""Columns of the script's grid, and of its finer one."""
HEIGHT_STEP_DEG = 5
FIRST_AZIMUTH, LAST_AZIMUTH = 195, 355
HEIGHTS = tuple(range(15, 86, HEIGHT_STEP_DEG))
_LOW_HEIGHTS = 2
_ENTRY_AZIMUTH = 285

_MEASURED = ("clear", "thin", "blocked")
_STATES = (*_MEASURED, "not_measured")


def scan_order(is_fine: bool) -> list[tuple[int, int]]:
    """List the spots of the grid in the order the scan looks at them.

    The same as ``map_order`` of the scan script.

    Parameters
    ----------
    is_fine : `bool`
        Columns 5 degrees apart instead of 10.

    Returns
    -------
    spots : `list` [`tuple` [`int`, `int`]]
        Azimuth and height.
    """
    step = FINE_AZIMUTH_STEP_DEG if is_fine else AZIMUTH_STEP_DEG
    columns = range(FIRST_AZIMUTH, LAST_AZIMUTH + 1, step)
    low, high = HEIGHTS[:_LOW_HEIGHTS], HEIGHTS[_LOW_HEIGHTS:]
    west = [azimuth for azimuth in reversed(columns) if azimuth <= _ENTRY_AZIMUTH]
    north = [azimuth for azimuth in columns if azimuth > _ENTRY_AZIMUTH]
    spots: list[tuple[int, int]] = []
    for index, azimuth in enumerate(west):
        spots += [(azimuth, height) for height in (high if index % 2 == 0 else high[::-1])]
    for index, azimuth in enumerate(north):  # begins high, on the way back
        spots += [(azimuth, height) for height in (high[::-1] if index % 2 == 0 else high)]
    for index, azimuth in enumerate(reversed(columns)):  # the low heights
        spots += [(azimuth, height) for height in (low[::-1] if index % 2 == 0 else low)]
    return spots


def _is_fine(spots: Sequence[SkylineSpot]) -> bool:
    """Say whether a map has spots between the columns of the coarse grid.

    Returns
    -------
    is_fine : `bool`
        `True` if so.
    """
    return any((spot["azimuth_deg"] - FIRST_AZIMUTH) % AZIMUTH_STEP_DEG != 0 for spot in spots)


def _still_to_come(
    spots: Sequence[SkylineSpot], newest: tuple[float, float] | None
) -> tuple[list[SkylinePlace], SkylinePlace | None]:
    """Work out what a running scan has not looked at, and where it is.

    Parameters
    ----------
    spots : `~collections.abc.Sequence` [`dict`]
        The spots saved.
    newest : `tuple` [`float`, `float`] or `None`
        Azimuth and height of the spot saved last.

    Returns
    -------
    planned : `list` [`dict`]
        Spots of the grid that the map does not hold.
    current : `dict` or `None`
        The first spot after the newest one that has no reading; `None` when
        the scan has nothing left ahead of it.
    """
    order = scan_order(_is_fine(spots))
    saved = {(spot["azimuth_deg"], spot["height_deg"]) for spot in spots}
    read = {(spot["azimuth_deg"], spot["height_deg"]) for spot in spots if spot["state"] != "not_measured"}
    planned: list[SkylinePlace] = [
        {"azimuth_deg": azimuth, "height_deg": height}
        for azimuth, height in order
        if (azimuth, height) not in saved
    ]
    after = order.index(newest) + 1 if newest in order else 0
    current: SkylinePlace | None = next(
        (
            {"azimuth_deg": azimuth, "height_deg": height}
            for azimuth, height in order[after:]
            if (azimuth, height) not in read
        ),
        None,
    )
    return planned, current


def _reading(entry: dict[str, Any]) -> Reading:
    """Take a measured spot of the file as a reading.

    Parameters
    ----------
    entry : `dict`
        The spot as the scan saved it.

    Returns
    -------
    reading : `Reading`
        Its state and the light it lost.
    """
    numbers = entry.get("numbers") or {}
    return reading_of(
        entry["state"],
        level=numbers.get("level"),
        lost_share=numbers.get("lost_share"),
        is_doubtful=bool(entry.get("doubtful")),
    )


def _version(cells: list[SkyCell], answer: SkylineMapAnswer) -> str:
    """Give a short text that changes with what an app would draw.

    Returns
    -------
    version : `str`
        A digest of the cells and of the scan's state.
    """
    drawn = [
        cells,
        answer["min_altitude_deg"],
        answer["spots"],
        answer["planned"],
        answer["current"],
        answer["scanning"],
    ]
    return hashlib.sha256(json.dumps(drawn).encode("utf-8")).hexdigest()[:16]


class SkylineMapService:
    """Give the map of the sky, and tell when the scan's file changed.

    Parameters
    ----------
    folder : `~pathlib.Path`
        The scan's folder, ``skyline`` in the user's data folder.
    on_change : callable, optional
        Called by `look` when the map was written, or a scan went quiet.
    clock : callable, optional
        Gives the time in seconds since 1970. For tests.
    zones : callable, optional
        Gives the stored keep-out zones of the equipment in use.
    pictures : `PictureSky`, optional
        Says where good pictures were taken.
    telescope : callable, optional
        Gives the telescope in use with its limits, or `None`.
    """

    def __init__(
        self,
        folder: Path,
        on_change: Callable[[], None] | None = None,
        clock: Callable[[], float] = time.time,
        zones: Callable[[], list[HorizonZoneAnswer]] | None = None,
        pictures: PictureSky | None = None,
        telescope: Callable[[], Any] | None = None,
    ) -> None:
        """Keep the folder; what is there now is not news."""
        self._path = folder / "skyline_map.json"
        self._spot_path = folder / "skyline_map_spot.json"
        self._on_change = on_change
        self._clock = clock
        self._zones = zones
        self._pictures = pictures
        self._telescope = telescope
        # The pictures are read only once an app has asked for the map.
        self._is_wanted = False
        self._lock = threading.Lock()
        # The size and time of the file the spots were read from.
        self._read_from: tuple[int, int] | None = None
        self._spots: list[SkylineSpot] = []
        self._newest: tuple[float, float] | None = None
        self._readings: dict[tuple[int, int], Reading] = {}
        # The observing night of the map's first reading.
        self._first_night: str | None = None
        with self._lock:
            self._told = self._news()

    def get_skyline_map(self, view: Literal["even", "raw"] = "even") -> SkylineMapAnswer:
        """Give the whole sky, and what a running scan is doing.

        Parameters
        ----------
        view : `str`, optional
            ``even`` averages neighboring readings, so bare branches do not
            look like a checkerboard. ``raw`` leaves them as measured.

        Returns
        -------
        answer : `dict`
            The cells of the sky, the minimum altitude, the spots of the
            newest map that could be read, and while a scan runs those still
            to come and the one being looked at. ``version`` changes with any
            of it, and is empty when there is nothing to draw.
        """
        self._is_wanted = True
        zones = [] if self._zones is None else self._zones()
        lowest = self._minimum_altitude()
        if self._pictures is not None:
            self._pictures.refresh()
        with self._lock:
            self._read()
            planned: list[SkylinePlace] = []
            current: SkylinePlace | None = None
            is_scanning = self._is_fresh()
            if is_scanning:
                planned, current = _still_to_come(self._spots, self._newest)
                is_scanning = current is not None
            step = FINE_AZIMUTH_STEP_DEG if _is_fine(self._spots) else AZIMUTH_STEP_DEG
            cells = sky_map(
                self._readings,
                zones,
                self._pictured_cells(step),
                step,
                is_even=view == "even",
                is_live=is_scanning,
                min_altitude_deg=lowest,
            )
            answer: SkylineMapAnswer = {
                "version": "",
                "scanning": is_scanning,
                "azimuth_step_deg": step,
                "height_step_deg": HEIGHT_STEP_DEG,
                "cells": cells,
                "min_altitude_deg": lowest,
                "spots": list(self._spots),
                "planned": planned if is_scanning else [],
                "current": current if is_scanning else None,
            }
            if cells or lowest or self._read_from is not None:
                answer["version"] = _version(cells, answer)
            return answer

    def _minimum_altitude(self) -> float:
        """Give the lowest altitude the telescope in use points at.

        Returns
        -------
        altitude : `float`
            In degrees; 0 when the limit is off, is not above the horizon, or
            no telescope is set up.
        """
        if self._telescope is None:
            return 0.0
        try:
            telescope = self._telescope()
        except AstrometricsError as error:
            logger.debug("No minimum altitude is shown: %s", error)
            return 0.0
        if telescope is None or not telescope.altitude_limits_enabled:
            return 0.0
        return max(float(telescope.min_altitude_deg), 0.0)

    def _pictured_cells(self, step: int) -> set[tuple[int, int]]:
        """Give the cells with good pictures taken from the map's spot.

        Parameters
        ----------
        step : `int`
            How wide a column of cells is.

        Returns
        -------
        cells : `set` [`tuple`]
            As `cell_of` names them; none when the spot's start is unknown.
        """
        since = self._spot_since()
        if self._pictures is None or since is None:
            return set()
        return {
            cell_of(azimuth, height, step)
            for night, azimuth, height in self._pictures.pointings()
            if night >= since
        }

    def _spot_since(self) -> str | None:
        """Give the first observing night that counts for the map's spot.

        Returns
        -------
        night : `str` or `None`
            ``YYYY-MM-DD``, from the file beside the map if it says, else the
            night of the map's first reading.
        """
        try:
            saved = json.loads(self._spot_path.read_text(encoding="utf-8"))["spot_since"]
            return date.fromisoformat(saved).isoformat()
        except (OSError, ValueError, KeyError, TypeError) as error:
            if not isinstance(error, FileNotFoundError):
                logger.debug("The skyline map's spot file cannot be read: %s", error)
        return self._first_night

    def look(self) -> None:
        """Call ``on_change`` when the map is new, or its scan went quiet.

        It only asks the size and time of the file, unless they changed. It
        also has new pictures read in the background, which tell of a change
        themselves.
        """
        if self._is_wanted and self._pictures is not None:
            self._pictures.refresh()
        with self._lock:
            news = self._news()
            if news == self._told:
                return
            self._told = news
        if self._on_change is not None:
            self._on_change()

    def _news(self) -> tuple[tuple[int, int] | None, bool]:
        """Read the file if it changed, and give what an app would see change.

        Returns
        -------
        news : `tuple`
            The file the spots are from, and whether it is freshly written.
        """
        self._read()
        return self._read_from, self._is_fresh()

    def _is_fresh(self) -> bool:
        """Say whether the map was written lately enough for a running scan.

        Returns
        -------
        is_fresh : `bool`
            `True` if so.
        """
        return self._read_from is not None and self._clock() - self._read_from[0] / 1e9 < SCAN_QUIET_S

    def _read(self) -> None:
        """Read the map if the file changed since the last good read.

        A file that cannot be read leaves the last good map in place, and is
        tried again at the next look.
        """
        try:
            status = self._path.stat()
        except OSError:
            self._read_from, self._spots, self._newest = None, [], None
            self._readings, self._first_night = {}, None
            return
        state = (status.st_mtime_ns, status.st_size)
        if state == self._read_from:
            return
        try:
            saved: list[Any] = json.loads(self._path.read_text(encoding="utf-8"))["spots"]
            spots: list[SkylineSpot] = [
                {
                    "azimuth_deg": entry["azimuth"],
                    "height_deg": entry["height"],
                    "state": entry["state"],
                    "doubtful": bool(entry.get("doubtful", False)),
                }
                for entry in saved
                if entry["state"] in _STATES
            ]
            newest = max(saved, key=lambda entry: datetime.fromisoformat(entry["time"]), default=None)
            newest_place = None if newest is None else (newest["azimuth"], newest["height"])
            measured = [entry for entry in saved if entry["state"] in _MEASURED]
            readings = {(entry["azimuth"], entry["height"]): _reading(entry) for entry in measured}
            first = min((datetime.fromisoformat(entry["time"]) for entry in measured), default=None)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            logger.debug("The skyline map cannot be read: %s", error)
            return
        self._read_from, self._spots, self._newest = state, spots, newest_place
        self._readings = readings
        self._first_night = None if first is None else observing_night_id(first.timestamp())
