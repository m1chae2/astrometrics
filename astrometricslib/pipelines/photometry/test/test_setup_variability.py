"""Purpose: Tests that variability is measured on each setup and filter alone.

Description: A star seen with two setups has two variability entries. Each
entry's indices, p-value, q-value and point counts come from that setup's
points only, and the false-discovery value runs over the stars of that setup.
These tests build a field seen with two setups where one star varies in one
setup only, and check the entries, the views of a star, the rows a run writes
straight from its arrays and the light curve a saved star gives back.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.photometry.batch import (
    assess_each_setup,
    build_stars_to_store,
    save_light_curve_rows,
    states_with_points,
)
from astrometricslib.pipelines.photometry.test.state_helpers import make_frame_table, make_state
from astrometricslib.pipelines.photometry.working_light_curve import (
    FrameTable,
    WorkingLightCurve,
    build_variability_records,
    split_by_setup,
)

_FRAMES_PER_SETUP = 60
_STAR_COUNT = 40


def _two_setup_frames() -> FrameTable:
    """Build a frame table of two setups, one after the other.

    Returns
    -------
    frames : `FrameTable`
        The first 60 frames are setup ``red`` with filter ``R``; the next 60
        are setup ``green`` with filter ``G``.
    """
    first = make_frame_table(_FRAMES_PER_SETUP, session_id="night1")
    second = make_frame_table(_FRAMES_PER_SETUP, day_offset=1.0, session_id="night2")
    first.configuration_id = ["red"] * _FRAMES_PER_SETUP
    first.filter = ["R"] * _FRAMES_PER_SETUP
    second.configuration_id = ["green"] * _FRAMES_PER_SETUP
    second.filter = ["G"] * _FRAMES_PER_SETUP
    first.path.extend(second.path)
    first.start_utc.extend(second.start_utc)
    for name in ("session_id", "configuration_id", "filter", "channel", "job_id"):
        getattr(first, name).extend(getattr(second, name))
    first.exposure_s = np.concatenate([first.exposure_s, second.exposure_s])
    return first


def _field(varying_in: str | None) -> list:
    """Build a field of stars seen in both setups.

    Parameters
    ----------
    varying_in : `str` or `None`
        ``"green"`` makes star 0 vary strongly in the green setup only.

    Returns
    -------
    states : `list` [`StarRunState`]
        The stars, each with 120 points, 60 in each setup.
    """
    rng = np.random.default_rng(11)
    states = []
    for index in range(_STAR_COUNT):
        values = 1.0 + rng.normal(0.0, 0.01, 2 * _FRAMES_PER_SETUP)
        if index == 0 and varying_in == "green":
            values[_FRAMES_PER_SETUP:] += 0.3 * np.sin(np.linspace(0.0, 12.0, _FRAMES_PER_SETUP))
        state = make_state(f"S{index}", values, row=index, ra_deg=10.0 + 0.001 * index, dec_deg=20.0)
        state.curve.normalized_err = np.full(values.size, 0.01)
        state.curve.detrended_err = np.full(values.size, 0.01)
        state.curve.flux = 1000.0 * values
        state.curve.flux_err = np.full(values.size, 10.0)
        states.append(state)
    return states


def test_a_star_is_split_into_one_view_per_setup() -> None:
    """The views hold only their setup's points and carry no results."""
    frames = _two_setup_frames()
    state = _field("green")[0]
    state.p_value = 0.5

    views = split_by_setup(state, frames)

    assert list(views) == [("red", "R"), ("green", "G")]
    assert all(len(view.curve) == _FRAMES_PER_SETUP for view in views.values())
    assert all(view.p_value is None for view in views.values())


def test_a_star_of_one_setup_is_its_own_view() -> None:
    """Nothing is copied when every point is of one setup."""
    frames = make_frame_table(30)
    state = make_state("S", np.ones(30))

    assert split_by_setup(state, frames) == {("config", "L"): state}


def test_each_entry_is_measured_on_its_own_setup() -> None:
    """A star that varies in the green setup only is flagged there only."""
    frames = _two_setup_frames()
    states = _field("green")

    assert assess_each_setup(states, frames) == 2
    records = {record.configuration_id: record for record in build_variability_records(states[0], frames)}

    assert records["red"].point_count == records["green"].point_count == _FRAMES_PER_SETUP
    assert records["green"].reduced_chi_square > 20 * records["red"].reduced_chi_square
    assert records["green"].q_value < 0.01 < records["red"].q_value
    assert records["red"].q_family == records["green"].q_family == _STAR_COUNT


def test_a_star_with_one_setup_keeps_the_entry_of_its_own_fields() -> None:
    """Without views, the star's own indices fill its one entry."""
    frames = make_frame_table(20)
    state = make_state("S", np.ones(20))
    state.reduced_chi_square = 1.3
    state.q_value = 0.4

    (record,) = build_variability_records(state, frames, 7)

    assert record.reduced_chi_square == pytest.approx(1.3)
    assert (record.q_value, record.q_family) == (0.4, 7)


class _RecordingAccess:
    """Stands in for the catalog access; keeps the rows written."""

    def __init__(self) -> None:
        """Start with nothing written."""
        self.written: dict[str, dict] = {}

    def write_light_curve_rows(
        self,
        star_id: str,
        columns: dict,
        *,
        light_curve_meta: dict | None = None,
        replaced_frames: list | None = None,
    ) -> int:
        """Keep one write.

        Parameters
        ----------
        star_id : `str`
            The star.
        columns : `dict`
            The columns written.
        light_curve_meta : `dict`, optional
            The table meta.
        replaced_frames : `list`, optional
            The frames whose earlier rows go.

        Returns
        -------
        count : `int`
            The number of rows.
        """
        self.written[star_id] = {"columns": columns, "meta": light_curve_meta}
        return len(columns["flux"])


def test_rows_are_written_from_the_arrays_and_the_table_is_built_when_read() -> None:
    """The write gets plain columns; the table builds on first read."""
    frames = _two_setup_frames()
    states = _field(None)[:3]
    states[0].saturated_points = WorkingLightCurve.from_raw(
        time_bjd=np.array([states[0].curve.time_bjd[0] + 0.001]),
        time_utc=np.array([states[0].curve.time_utc[0] + 60.0]),
        flux=np.array([9.0e4]),
        flux_err=np.array([10.0]),
        airmass=np.array([1.1]),
        saturated=np.array([True]),
        nonlinear=np.array([1], dtype=np.int8),
        frame_index=np.array([0]),
    )
    stars = build_stars_to_store(
        states,
        frames=frames,
        session_frame_counts={},
        meta={"time_basis": "BJD_TDB"},
        star_list=None,
        job_id="job",
        target_id="T",
        with_light_curve=False,
    )
    access = _RecordingAccess()

    count = save_light_curve_rows(
        stars,
        states_with_points(states),
        catalog_access=access,
        frames=frames,
        meta={"time_basis": "BJD_TDB"},
        target_id="T",
    )

    assert count == 3
    columns = access.written["S0"]["columns"]
    assert len(columns["flux"]) == 2 * _FRAMES_PER_SETUP + 1
    assert columns["saturated"].sum() == 1
    assert bool(columns["nonlinear"][columns["saturated"]][0]) is True
    assert stars[0]._holds_part("light_curve")
    table = stars[0].light_curve
    assert len(table) == 2 * _FRAMES_PER_SETUP + 1
    assert table.meta["time_basis"] == "BJD_TDB"
