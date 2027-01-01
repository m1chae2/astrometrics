"""Purpose: Test the rules that decide each cell of the sky map.

Description: Each rule gets a small made-up map. One more test runs the rules
over the first real skyline scan, kept in ``fixtures`` without the pictures'
block numbers; it holds no place, only directions and times.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from backend.services.observatory.sky_map import Reading, cell_of, reading_of, sky_map

_REAL_MAP = Path(__file__).parent / "fixtures" / "skyline_map_first_scan.json"

CLEAR = reading_of("clear", level=1.0, lost_share=0.0)
THIN = reading_of("thin", level=0.8, lost_share=0.1)
BLOCKED = reading_of("blocked", level=0.6, lost_share=0.25)
SOLID = reading_of("blocked", level=0.1, lost_share=0.05)


def _zone(start: float, end: float, altitude: float) -> dict[str, float]:
    """Make a stored keep-out zone.

    Returns
    -------
    zone : `dict` [`str`, `float`]
        The zone.
    """
    return {"azimuth_start_deg": start, "azimuth_end_deg": end, "min_clear_altitude_deg": altitude}


def _map(
    readings: dict[tuple[int, int], Reading] | None = None,
    zones: list[dict[str, float]] | None = None,
    pictured: set[tuple[int, int]] | None = None,
    step: int = 10,
    **options: Any,
) -> dict[tuple[int, int], Any]:
    """Run the rules and file the cells by azimuth and height.

    Returns
    -------
    cells : `dict`
        Each cell by its middle.
    """
    cells = sky_map(readings or {}, zones or [], pictured or set(), step, **options)
    return {(cell["azimuth_deg"], cell["height_deg"]): cell for cell in cells}


def _say(cell: Any) -> tuple[str, str, bool]:
    """Give what a cell says.

    Returns
    -------
    said : `tuple`
        State, source and whether it is assumed.
    """
    return cell["state"], cell["source"], cell["assumed"]


def test_the_cells_cover_the_whole_sky_above_the_horizon() -> None:
    """36 columns around the scan's spots, 19 rows; 72 for a finer scan."""
    cells = _map({(195, 45): CLEAR})

    assert len(cells) == 36 * 19
    assert {azimuth for azimuth, _ in cells} == set(range(5, 360, 10))
    assert {height for _, height in cells} == set(range(0, 91, 5))
    assert {azimuth for azimuth, _ in _map({(200, 45): CLEAR}, step=5)} == set(range(0, 360, 5))


def test_with_no_reading_and_no_zone_there_is_no_map() -> None:
    """With no skyline everything stays as it was, pictures or not."""
    assert sky_map({}, [], {(95, 45)}, 10) == []


@pytest.mark.parametrize(
    ("point", "step", "cell"),
    [
        ((195.0, 45.0), 10, (195, 45)),
        ((199.9, 47.4), 10, (195, 45)),
        ((200.0, 47.5), 10, (205, 50)),
        ((359.0, 2.0), 10, (355, 0)),
        ((0.0, 90.0), 10, (5, 90)),
        ((358.0, 45.0), 5, (0, 45)),
        ((202.4, 45.0), 5, (200, 45)),
    ],
)
def test_a_point_lies_in_one_cell(point: tuple[float, float], step: int, cell: tuple[int, int]) -> None:
    """Columns and rows are named by their middle."""
    assert cell_of(*point, step) == cell


def test_the_light_lost_of_a_dark_view_comes_from_its_level() -> None:
    """An evenly dark view hides little unevenness, but it is solid."""
    assert (SOLID.loss, SOLID.is_solid) == (0.9, True)
    assert (BLOCKED.loss, BLOCKED.is_solid) == (0.25, False)
    assert reading_of("blocked", level=0.7, lost_share=0.4).is_solid
    assert reading_of("thin").loss == pytest.approx(0.1)


def test_a_reading_counts_over_the_zone_and_the_zone_fills_the_rest() -> None:
    """Below a zone's height is blocked; above it clear if under 90."""
    cells = _map({(15, 30): CLEAR}, [_zone(10, 20, 37.5), _zone(20, 30, 90)], is_live=True)

    assert _say(cells[15, 30]) == ("clear", "measured", False)
    assert _say(cells[15, 35]) == ("blocked", "zone", False)
    assert _say(cells[15, 40]) == ("clear", "zone", False)
    assert _say(cells[25, 85]) == ("blocked", "zone", False)
    assert _say(cells[25, 90]) == ("unknown", "none", False)
    assert _say(cells[45, 10]) == ("unknown", "none", False)


def test_a_zone_across_north_covers_both_sides() -> None:
    """A zone from 350 to 10 takes the columns at 355 and 5."""
    cells = _map(zones=[_zone(-10, 10, 30)], is_live=True)

    assert cells[355, 10]["state"] == cells[5, 10]["state"] == "blocked"
    assert cells[15, 10]["state"] == cells[345, 10]["state"] == "unknown"


def test_under_a_blocked_lowest_reading_is_assumed_blocked() -> None:
    """Trees do not float, but this was not measured."""
    cells = _map({(195, 35): BLOCKED, (195, 45): CLEAR})

    assert [_say(cells[195, height]) for height in (0, 30)] == [("blocked", "below_blocked", True)] * 2
    assert _say(cells[195, 35])[1] == "measured"
    # A gap between readings is left open: the rule reaches only downward.
    assert cells[195, 40]["state"] == "unknown"


def test_under_a_thin_lowest_reading_nothing_is_assumed() -> None:
    """A thin view says nothing about what stands under it."""
    cells = _map({(205, 15): THIN, (205, 30): BLOCKED})

    assert {cells[205, height]["state"] for height in (0, 5, 10, 20, 25)} == {"unknown"}


def test_above_a_highest_clear_or_thin_reading_is_assumed_clear() -> None:
    """Also over a zone that reaches 90; a blocked top concludes nothing."""
    cells = _map({(305, 40): THIN, (315, 40): BLOCKED}, [_zone(300, 310, 90)])

    assert [_say(cells[305, height]) for height in (45, 90)] == [("clear", "above_clear", True)] * 2
    assert _say(cells[305, 35]) == ("blocked", "zone", False)
    assert cells[315, 45]["state"] == "unknown"


def test_a_picture_opens_a_cell_unless_the_scan_saw_it_blocked() -> None:
    """The scan counts over the picture, and is then doubtful."""
    cells = _map(
        {(195, 45): BLOCKED, (205, 45): THIN, (215, 45): CLEAR},
        [_zone(300, 310, 90)],
        {(195, 45), (205, 45), (215, 45), (305, 70), (95, 45)},
        is_even=False,
    )

    assert _say(cells[195, 45]) == ("blocked", "measured", False)
    assert cells[195, 45]["doubtful"]
    assert _say(cells[205, 45]) == ("clear", "picture", True)
    assert _say(cells[215, 45]) == ("clear", "measured", False)
    assert _say(cells[305, 70]) == ("clear", "picture", True)
    assert _say(cells[95, 45]) == ("clear", "picture", True)


def test_straight_up_opens_when_most_of_the_ring_under_it_is_clear() -> None:
    """Most of what is known at 75 and 80 degrees, all around."""
    open_ring = _map({(195, 75): CLEAR, (205, 75): CLEAR, (215, 75): BLOCKED})
    # A column far from the readings shows the rule.
    assert _say(open_ring[95, 85]) == ("clear", "above_clear", True)
    assert _say(open_ring[95, 90]) == ("clear", "above_clear", True)
    assert open_ring[95, 80]["state"] == "unknown"

    closed_ring = _map({(195, 75): CLEAR, (205, 75): BLOCKED, (215, 75): BLOCKED})
    assert closed_ring[95, 85]["state"] == "unknown"


def test_a_running_scan_shows_only_readings_and_zones() -> None:
    """Nothing is concluded while the scan may still change it."""
    cells = _map(
        {(195, 35): BLOCKED, (205, 40): CLEAR}, pictured={(95, 45)}, is_live=True, min_altitude_deg=15
    )

    assert {cells[195, 30]["state"], cells[205, 60]["state"], cells[95, 45]["state"]} == {"unknown"}
    assert cells[195, 35]["state"] == "blocked"
    assert cells[95, 5]["state"] == "below_limit"


@pytest.mark.parametrize(
    ("limit", "below"), [(0.0, []), (15.0, [0, 5, 10]), (17.5, [0, 5, 10, 15]), (2.5, [0])]
)
def test_a_cell_is_below_the_limit_only_when_all_of_it_is(limit: float, below: list[int]) -> None:
    """Its upper edge must be at or under the minimum altitude."""
    cells = _map({(195, 45): BLOCKED}, [_zone(190, 200, 60)], {(195, 5)}, min_altitude_deg=limit)

    assert [height for height in range(0, 91, 5) if cells[195, height]["state"] == "below_limit"] == below
    if below:
        assert _say(cells[195, 0]) == ("below_limit", "limit", False)
        assert not cells[195, 0]["doubtful"]


def test_the_even_view_takes_the_clear_dots_out_of_a_checkerboard() -> None:
    """Clear views among mild twig views become thin; the twigs stay."""
    readings = {
        (azimuth, height): BLOCKED if (azimuth + height * 2) % 20 == 5 else CLEAR
        for azimuth in (195, 205, 215, 225)
        for height in (20, 25, 30, 35)
    }
    raw, even = _map(readings, is_even=False), _map(readings)

    inner = [(azimuth, height) for azimuth in (205, 215) for height in (25, 30)]
    assert {raw[key]["state"] for key in inner} == {"clear", "blocked"}
    assert {(even[key]["state"], even[key]["loss"]) for key in inner} == {("thin", 0.125), ("blocked", 0.25)}


SOLID_ALL_ROUND = {
    (azimuth, height): SOLID for azimuth in (195, 205, 215, 225, 235) for height in (20, 25, 30)
}


@pytest.mark.parametrize(("open_cells", "state"), [(1, "blocked"), (2, "blocked"), (3, "thin")])
def test_the_even_view_keeps_a_gap_of_three_readings(open_cells: int, state: str) -> None:
    """A single open reading or a pair is averaged away; three are a gap."""
    gap = [(205, 20), (205, 25), (215, 30)][:open_cells]  # touching, also by a corner
    readings = SOLID_ALL_ROUND | dict.fromkeys(gap, THIN)

    cells = _map(readings)

    assert {cells[key]["state"] for key in gap} == {state}
    if state == "thin":
        assert {cells[key]["loss"] for key in gap} == {0.1}


@pytest.mark.parametrize(
    ("loss", "open_around", "state"),
    [(0.18, 8, "clear"), (0.18, 5, "thin"), (0.18, 4, "blocked"), (0.2, 8, "blocked")],
)
def test_the_even_view_opens_a_blocked_reading_only_among_open_ones(
    loss: float, open_around: int, state: str
) -> None:
    """It must have lost little, with five clear or thin readings around."""
    around = [(azimuth, height) for azimuth in (195, 205, 215) for height in (20, 25, 30)]
    around.remove((205, 25))
    readings = {key: CLEAR if index < open_around else BLOCKED for index, key in enumerate(around)}
    readings[205, 25] = reading_of("blocked", level=0.6, lost_share=loss)

    assert _map(readings)[205, 25]["state"] == state


def test_the_even_view_never_opens_a_solid_cell() -> None:
    """A trunk among clear views stays, with its own loss."""
    readings = {(azimuth, height): CLEAR for azimuth in (195, 205, 215) for height in (20, 25, 30)}
    readings[205, 25] = SOLID

    cells = _map(readings)

    assert (cells[205, 25]["state"], cells[205, 25]["loss"]) == ("blocked", 0.9)


def test_the_even_view_keeps_open_sky_clear() -> None:
    """A clear cell with four clear neighbors stays clear beside a trunk."""
    readings = {(azimuth, height): CLEAR for azimuth in (195, 205, 215) for height in (20, 25, 30)}
    readings[205, 25] = SOLID

    cells = _map(readings)

    # Under the trunk: four clear neighbors, so it stays clear although the
    # average alone would say blocked. A corner has two, and is averaged.
    assert (cells[205, 20]["state"], cells[205, 20]["loss"]) == ("clear", 0.15)
    assert (cells[195, 20]["state"], cells[195, 20]["loss"]) == ("thin", 0.1)


def _real_readings() -> dict[tuple[int, int], Reading]:
    """Read the first real scan.

    Returns
    -------
    readings : `dict`
        What it measured.
    """
    spots = json.loads(_REAL_MAP.read_text(encoding="utf-8"))["spots"]
    return {
        (spot["azimuth"], spot["height"]): reading_of(
            spot["state"],
            (spot.get("numbers") or {}).get("level"),
            (spot.get("numbers") or {}).get("lost_share"),
        )
        for spot in spots
        if spot["state"] != "not_measured"
    }


def test_the_first_real_scan() -> None:
    """Under thin views at 15 degrees stays unknown, then the limit."""
    readings = _real_readings()
    assert len(readings) == 207
    cells = _map(readings)

    # Azimuth 195 was measured only at 35 and 40, both blocked.
    assert [_say(cells[195, height]) for height in (15, 30)] == [("blocked", "below_blocked", True)] * 2
    # Azimuth 205 and 225 are thin at 15 degrees.
    assert {cells[azimuth, height]["state"] for azimuth in (205, 225) for height in (0, 5, 10)} == {"unknown"}
    assert all(cells[key]["state"] == "blocked" for key, reading in readings.items() if reading.is_solid)
    raw = _map(readings, is_even=False)
    assert all(raw[key]["state"] == reading.state for key, reading in readings.items())

    def jumps(sky: dict[tuple[int, int], Any]) -> int:
        """Count measured neighbors along the sky that differ.

        Returns
        -------
        count : `int`
            The checkerboard's edges.
        """
        return sum(
            sky[azimuth, height]["state"] != sky[azimuth + 10, height]["state"]
            for azimuth, height in readings
            if (azimuth + 10, height) in readings
        )

    assert jumps(cells) < jumps(raw)
    # The slot at azimuth 235: four thin readings in a column stay open.
    assert [raw[235, height]["state"] for height in (40, 45, 50, 55)] == ["thin"] * 4
    assert {cells[235, height]["state"] for height in (40, 45, 50, 55)} <= {"clear", "thin"}
    # Beside it a blocked reading with four open neighbors stays blocked.
    assert cells[225, 50]["state"] == "blocked"
    assert all(
        cells[key]["state"] == "blocked"
        for key, reading in readings.items()
        if reading.state == "blocked" and reading.loss >= 0.2
    )
    limited = _map(readings, min_altitude_deg=15)
    assert {limited[azimuth, height]["state"] for azimuth in (195, 205) for height in (0, 5, 10)} == {
        "below_limit"
    }
    assert not any(
        cell["assumed"] and cell["state"] == "blocked" and cell["height_deg"] < 15
        for cell in limited.values()
    )
