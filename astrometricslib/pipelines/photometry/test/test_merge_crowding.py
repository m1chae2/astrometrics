"""Purpose: Test that merging sessions keeps a star's crowding fields.

Description: Each session measures crowding on its own reference frame. A
real M 27 run lost these fields for 484 of 773 stars because the merge of
two sessions' light curves did not copy them, so the crowded flag protected
only the stars seen on one night. The merge now keeps the worst case: a star
crowded on any night stays crowded, the nearest neighbor is the closest one
seen (with its own flux ratio), and the masked sky share is the largest.
The stars here are run states (`StarRunState`) with hand-set crowding fields.
"""

import pytest

from astrometricslib.pipelines.photometry.batch import _merge_light_curves
from astrometricslib.pipelines.photometry.test.state_helpers import make_state
from astrometricslib.pipelines.photometry.working_light_curve import StarRunState


def _segment(
    night: int,
    *,
    crowded: bool | None,
    distance_px: float | None = None,
    ratio: float | None = None,
    masked: float | None = None,
) -> StarRunState:
    """Build one night's two-point star with crowding fields.

    Parameters
    ----------
    night : `int`
        The number of days after the first night, so each segment has its
        own times.
    crowded : `bool` or `None`
        The segment's crowded flag.
    distance_px, ratio, masked : `float` or `None`, optional
        The nearest-neighbor distance, its flux ratio, and the masked sky
        share.

    Returns
    -------
    state : `StarRunState`
        The segment.
    """
    state = make_state("star", [1.0, 1.0], day_offset=float(night), minutes=1.0)
    state.crowded = crowded
    state.nearest_neighbor_distance_px = distance_px
    state.nearest_neighbor_flux_ratio = ratio
    state.masked_sky_fraction = masked
    return state


def test_a_star_crowded_on_one_night_stays_crowded_with_the_closer_neighbor() -> None:
    """Crowded on either night means crowded; the pair comes from one night."""
    merged = _merge_light_curves(
        _segment(23, crowded=False, distance_px=7.5, ratio=0.9, masked=0.05),
        _segment(24, crowded=True, distance_px=3.4, ratio=0.2, masked=0.01),
    )

    assert merged.crowded is True
    assert merged.nearest_neighbor_distance_px == pytest.approx(3.4)
    assert merged.nearest_neighbor_flux_ratio == pytest.approx(0.2)
    assert merged.masked_sky_fraction == pytest.approx(0.05)
    assert len(merged.curve) == 4


def test_two_uncrowded_nights_stay_uncrowded() -> None:
    """Both nights recorded the star as clear, so the merged star is clear."""
    merged = _merge_light_curves(_segment(23, crowded=False), _segment(24, crowded=False))

    assert merged.crowded is False
    assert merged.nearest_neighbor_distance_px is None


def test_a_night_without_crowding_fields_does_not_erase_the_other() -> None:
    """A segment with no crowding recorded keeps the other one."""
    merged = _merge_light_curves(
        _segment(23, crowded=None), _segment(24, crowded=True, distance_px=4.0, ratio=0.5, masked=0.1)
    )

    assert merged.crowded is True
    assert merged.nearest_neighbor_distance_px == pytest.approx(4.0)
    assert merged.nearest_neighbor_flux_ratio == pytest.approx(0.5)
    assert merged.masked_sky_fraction == pytest.approx(0.1)


def test_three_nights_keep_the_worst_case() -> None:
    """Merging night by night keeps the worst case at each step."""
    merged = _merge_light_curves(
        _merge_light_curves(
            _segment(23, crowded=False, distance_px=6.0, ratio=0.3, masked=0.0),
            _segment(24, crowded=True, distance_px=3.0, ratio=1.0, masked=0.2),
        ),
        _segment(25, crowded=False, distance_px=5.0, ratio=0.1, masked=0.1),
    )

    assert merged.crowded is True
    assert (merged.nearest_neighbor_distance_px, merged.nearest_neighbor_flux_ratio) == pytest.approx((
        3.0,
        1.0,
    ))
    assert merged.masked_sky_fraction == pytest.approx(0.2)


def test_no_crowding_recorded_anywhere_stays_unknown() -> None:
    """Segments with no crowding fields merge to `None`, not `False`."""
    merged = _merge_light_curves(_segment(23, crowded=None), _segment(24, crowded=None))

    assert merged.crowded is None
    assert merged.masked_sky_fraction is None
