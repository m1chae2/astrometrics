"""Purpose: Decide what each part of the sky above the horizon is like.

Description: The sky is cut into cells, 10 degrees of azimuth wide (5 for a
finer scan) and 5 degrees tall. Each is clear, thin (bare twigs), blocked or
unknown. A cell that lies wholly below the telescope's minimum altitude is
``below_limit`` whatever stands there. For the others, the rules in the order
they are applied:

1. A cell the skyline scan measured takes its reading. A cell it did not
   measure takes the stored keep-out zone: blocked below the zone's height,
   clear above it if that height is under 90.
2. Trees do not float. If the lowest measured cell of a direction is blocked,
   the cells under it are blocked too.
3. If the highest measured cell of a direction is clear or thin, everything
   above it is clear.
4. A cell in which good pictures were taken is clear. If the scan measured it
   as blocked, the scan counts and the cell is marked doubtful.
5. Straight up: an unknown cell above 80 degrees is clear if most of the
   known cells at 75 and 80 degrees are clear.
6. The rest is unknown.

A cell that rules 2 to 5 decided is marked ``assumed``: nobody measured it.
They leave a zone's state alone where it already says the same.

The scan sees only the middle of each cell, so bare branches look like a
checkerboard. The "even" view averages the light lost over a measured cell
and its measured neighbors, but keeps the gaps the scan found: a run of clear
or thin readings stays open, and a blocked reading opens only where the view
lost little and open readings surround it. The "raw" view leaves the readings
as they are.

While a scan runs only rule 1 is applied, so the screen shows what was
measured and nothing that may still change.

Everything here is arithmetic on what it is given.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from backend.rpc_answers import SkyCell

__all__ = ["Reading", "cell_of", "reading_of", "sky_map"]

HEIGHT_STEP_DEG = 5
HEIGHTS = tuple(range(0, 91, HEIGHT_STEP_DEG))
"""The middle of each row of cells. The lowest and highest rows are half
tall."""
_AZIMUTH_OFFSET = 195
"""A column of the scan, so that the cells lie around its spots."""

DARK_LEVEL = 0.35
"""A view with less than this share of a clear sky's light is dark. The light
it lost is then taken from that share, because the unevenness within an
evenly dark view says little."""
SOLID_LOSS = 0.35
"""A view that lost more than this is solid: the trunk, a roof or thick
branches. Averaging never opens it. The scan's thin views lose at most 0.15."""
CLEAR_BELOW_LOSS = 0.05
"""An average loss under this is clear sky. The scan's clear views lose under
0.02."""
THIN_BELOW_LOSS = 0.15
"""An average loss under this is thin. The same limit as the scan's: fine for
pictures and spectra."""
CLEAR_AREA_NEIGHBORS = 4
"""A clear cell with this many clear neighbors, of 8, is part of open sky and
stays clear, if one of them is beside, above or below it. Corners alone do
not join an area: a checkerboard has four of them."""
OPEN_GROUP_CELLS = 3
"""Clear or thin readings that touch, this many or more, are a real gap, such
as a slot between two trunks. None of them is averaged to blocked."""
BLOCKED_OPENS_BELOW_LOSS = 0.20
BLOCKED_OPENS_NEIGHBORS = 5
"""Averaging may open a blocked reading only if it lost less than this and
this many of its 8 neighbors were measured clear or thin. Else the average of
its neighbors would invent sky that nobody saw."""
OVERHEAD_ABOVE_DEG = 80
"""Unknown cells above this height may be filled in from the ring below."""
OVERHEAD_RING_DEG = (75, 80)
"""The rows that decide what is straight up."""

_UNMEASURED_LOSS = {"clear": 0.0, "thin": 0.1, "blocked": 1.0}
"""The loss taken for a reading saved without its numbers."""

Cells = dict[tuple[int, int], SkyCell]


@dataclass(frozen=True)
class Reading:
    """What the scan measured in one cell.

    Attributes
    ----------
    state : `str`
        ``clear``, ``thin`` or ``blocked``.
    loss : `float`
        The share of the light lost, from 0 to 1.
    is_solid : `bool`
        So much is in the way that the cell is blocked in every view.
    is_doubtful : `bool`
        The pictures did not agree well enough to be sure.
    """

    state: Literal["clear", "thin", "blocked"]
    loss: float
    is_solid: bool
    is_doubtful: bool = False


def reading_of(
    state: Literal["clear", "thin", "blocked"],
    level: float | None = None,
    lost_share: float | None = None,
    is_doubtful: bool = False,
) -> Reading:
    """Turn what the scan saved of a spot into a reading.

    Parameters
    ----------
    state : `str`
        ``clear``, ``thin`` or ``blocked``.
    level : `float`, optional
        The light in the view, as a share of a clear sky's.
    lost_share : `float`, optional
        The share of the light lost to what is in the view.
    is_doubtful : `bool`, optional
        The scan was not sure.

    Returns
    -------
    reading : `Reading`
        With the loss that counts.
    """
    is_dark = level is not None and level < DARK_LEVEL
    if level is not None and is_dark:
        loss = 1.0 - level
    elif lost_share is not None:
        loss = lost_share
    else:
        loss = _UNMEASURED_LOSS[state]
    loss = min(max(float(loss), 0.0), 1.0)
    return Reading(state, loss, is_dark or loss > SOLID_LOSS, is_doubtful)


def _columns(step: int) -> list[int]:
    """List the middle azimuth of each column of cells.

    Returns
    -------
    azimuths : `list` [`int`]
        From north, eastward.
    """
    return [_AZIMUTH_OFFSET % step + column * step for column in range(360 // step)]


def cell_of(azimuth: float, height: float, step: int) -> tuple[int, int]:
    """Give the cell a point of the sky lies in.

    Parameters
    ----------
    azimuth, height : `float`
        The point, in degrees; the height from 0 to 90.
    step : `int`
        How wide a column is, in degrees.

    Returns
    -------
    cell : `tuple` [`int`, `int`]
        The azimuth and height of the cell's middle.
    """
    offset = _AZIMUTH_OFFSET % step
    column = int((azimuth - offset) % 360 / step + 0.5) % (360 // step)
    row = min(max(int(height / HEIGHT_STEP_DEG + 0.5), 0), len(HEIGHTS) - 1)
    return offset + column * step, HEIGHTS[row]


def _set(cell: SkyCell, state: Any, source: Any) -> None:
    """Give a cell a state from a zone, the limit, or one only concluded."""
    is_assumed = source not in ("zone", "limit")
    cell.update(state=state, source=source, loss=None, doubtful=False, assumed=is_assumed)


def _zone_top(zones: Sequence[Mapping[str, float]], azimuth: float) -> float | None:
    """Give the height below which the stored zones block a direction.

    Returns
    -------
    height : `float` or `None`
        `None` when no zone covers the azimuth.
    """
    tops = []
    for zone in zones:
        span = zone["azimuth_end_deg"] - zone["azimuth_start_deg"]
        width = min(span, 360.0) if span > 0 else span % 360.0
        if (azimuth - zone["azimuth_start_deg"]) % 360.0 < width:
            tops.append(zone["min_clear_altitude_deg"])
    return max(tops, default=None)


def _measured_and_zones(
    cells: Cells, readings: Mapping[tuple[int, int], Reading], zones: Sequence[Mapping[str, float]]
) -> None:
    """Fill the cells the scan measured, and the others from the zones."""
    for (azimuth, height), cell in cells.items():
        reading = readings.get((azimuth, height))
        if reading is not None:
            cell.update(
                state=reading.state, loss=reading.loss, doubtful=reading.is_doubtful, source="measured"
            )
            continue
        top = _zone_top(zones, azimuth)
        if top is None:
            continue
        if height < top:
            _set(cell, "blocked", "zone")
        elif top < 90:
            _set(cell, "clear", "zone")


def _carry_down_and_up(cells: Cells, readings: Mapping[tuple[int, int], Reading], azimuth: int) -> None:
    """Conclude what one direction's readings say about the rest of it."""
    measured = [height for height in HEIGHTS if (azimuth, height) in readings]
    if not measured:
        return
    if readings[azimuth, measured[0]].state == "blocked":
        for height in HEIGHTS:
            cell = cells[azimuth, height]
            if height < measured[0] and cell["state"] != "blocked":
                _set(cell, "blocked", "below_blocked")
    if readings[azimuth, measured[-1]].state != "blocked":
        for height in HEIGHTS:
            cell = cells[azimuth, height]
            if height > measured[-1] and cell["state"] != "clear":
                _set(cell, "clear", "above_clear")


def _pictured_sky(
    cells: Cells,
    readings: Mapping[tuple[int, int], Reading],
    pictured: Collection[tuple[int, int]],
) -> None:
    """Open the cells that good pictures were taken in."""
    for key in pictured:
        cell = cells.get(key)
        if cell is None:
            continue
        reading = readings.get(key)
        if reading is not None and reading.state == "blocked":
            cell["doubtful"] = True
        elif cell["state"] != "clear":
            _set(cell, "clear", "picture")


def _open_overhead(cells: Cells) -> None:
    """Fill in the sky straight up, when the ring around it is mostly clear.

    Near the zenith every direction is near, so the ring goes all the way
    round.
    """
    ring = [
        cell["state"]
        for (_, height), cell in cells.items()
        if height in OVERHEAD_RING_DEG and cell["state"] != "unknown"
    ]
    if 2 * ring.count("clear") <= len(ring):
        return
    for (_, height), cell in cells.items():
        if height > OVERHEAD_ABOVE_DEG and cell["state"] == "unknown":
            _set(cell, "clear", "above_clear")


def _near(key: tuple[int, int], step: int) -> list[tuple[tuple[int, int], int, int]]:
    """List the 8 cells around one, with how each lies to it.

    Returns
    -------
    neighbors : `list` [`tuple`]
        The cell, then the rows up and the columns east of it. A row off the
        sky is listed too; no cell has its name.
    """
    azimuth, height = key
    return [
        (((azimuth + turn * step) % 360, height + rise * HEIGHT_STEP_DEG), rise, turn)
        for rise in (-1, 0, 1)
        for turn in (-1, 0, 1)
        if (rise, turn) != (0, 0)
    ]


def _in_a_gap(open_cells: set[tuple[int, int]], step: int) -> set[tuple[int, int]]:
    """Give the clear and thin readings that belong to a real gap.

    Cells touch side by side or corner to corner.

    Returns
    -------
    cells : `set` [`tuple`]
        Those in a group of at least `OPEN_GROUP_CELLS`.
    """
    found: set[tuple[int, int]] = set()
    seen: set[tuple[int, int]] = set()
    for start in open_cells:
        if start in seen:
            continue
        group, waiting = {start}, [start]
        while waiting:
            for near, _, _ in _near(waiting.pop(), step):
                if near in open_cells and near not in group:
                    group.add(near)
                    waiting.append(near)
        seen |= group
        if len(group) >= OPEN_GROUP_CELLS:
            found |= group
    return found


def _even_out(cells: Cells, readings: Mapping[tuple[int, int], Reading], step: int) -> None:
    """Average each measured cell with the measured cells around it.

    The cell itself weighs 4, those beside, above and below it 2, and those at
    its corners 1. A solid cell stays blocked. A blocked reading opens only
    under `BLOCKED_OPENS_BELOW_LOSS` and `BLOCKED_OPENS_NEIGHBORS`. A clear or
    thin reading in a gap is never averaged to blocked, and a clear one in open
    sky stays clear.
    """
    clear = {key for key, cell in cells.items() if cell["state"] == "clear"}
    open_readings = {key for key, reading in readings.items() if reading.state != "blocked"}
    in_a_gap = _in_a_gap(open_readings, step)
    for key, cell in cells.items():
        if cell["source"] != "measured":
            continue
        reading = readings[key]
        if reading.is_solid:
            cell["state"] = "blocked"
            continue
        total, weights = 4 * reading.loss, 4
        open_around, clear_around, clear_beside = 0, 0, 0
        for near, rise, turn in _near(key, step):
            is_clear_near = near in clear
            open_around += near in open_readings
            clear_around += is_clear_near
            clear_beside += is_clear_near and 0 in (rise, turn)
            other = readings.get(near)
            if other is not None:
                weight = (1 if rise else 2) * (1 if turn else 2)
                total += weight * other.loss
                weights += weight
        may_open = reading.loss < BLOCKED_OPENS_BELOW_LOSS and open_around >= BLOCKED_OPENS_NEIGHBORS
        if reading.state == "blocked" and not may_open:
            continue
        loss = total / weights
        is_open_sky = clear_around >= CLEAR_AREA_NEIGHBORS and clear_beside > 0
        if key in clear and is_open_sky:
            cell["loss"] = round(loss, 3)
            continue
        state = "clear" if loss < CLEAR_BELOW_LOSS else "thin" if loss < THIN_BELOW_LOSS else "blocked"
        if state == "blocked" and key in in_a_gap:
            # The gap was seen: the cell keeps its own loss.
            cell["state"] = "thin"
            continue
        cell.update(state=state, loss=round(loss, 3))


def sky_map(
    readings: Mapping[tuple[int, int], Reading],
    zones: Sequence[Mapping[str, float]],
    pictured: Collection[tuple[int, int]],
    step: int,
    *,
    is_even: bool = True,
    is_live: bool = False,
    min_altitude_deg: float = 0.0,
) -> list[SkyCell]:
    """Put together the whole sky above the horizon.

    Parameters
    ----------
    readings : `~collections.abc.Mapping`
        What the scan measured, by azimuth and height of the cell's middle.
    zones : `~collections.abc.Sequence` [`~collections.abc.Mapping`]
        The stored keep-out zones, as ``observatory:get_horizon_zones`` gives
        them.
    pictured : `~collections.abc.Collection` [`tuple`]
        Cells in which good pictures were taken, as `cell_of` names them.
    step : `int`
        How wide a column is: 10 degrees, or 5.
    is_even : `bool`, optional
        Average the measured cells with their neighbors.
    is_live : `bool`, optional
        A scan is running: apply only the readings and the zones.
    min_altitude_deg : `float`, optional
        The lowest altitude the telescope points at; 0 for no limit.

    Returns
    -------
    cells : `list` [`dict`]
        Every cell, column by column; none when there are neither readings nor
        zones.
    """
    if not readings and not zones:
        return []
    cells: Cells = {
        (azimuth, height): {
            "azimuth_deg": azimuth,
            "height_deg": height,
            "state": "unknown",
            "loss": None,
            "doubtful": False,
            "source": "none",
            "assumed": False,
        }
        for azimuth in _columns(step)
        for height in HEIGHTS
    }
    _measured_and_zones(cells, readings, zones)
    if not is_live:
        for azimuth in _columns(step):
            _carry_down_and_up(cells, readings, azimuth)
        _pictured_sky(cells, readings, pictured)
        _open_overhead(cells)
        if is_even:
            _even_out(cells, readings, step)
    for (_, height), cell in cells.items():
        upper_edge = min(height + HEIGHT_STEP_DEG / 2, 90.0)
        if min_altitude_deg > 0 and upper_edge <= min_altitude_deg:
            _set(cell, "below_limit", "limit")
    return list(cells.values())
