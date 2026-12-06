"""Purpose: Tests of the star-match fit from frame pixels to stack pixels.

Description: Builds a synthetic stack star list, derives a frame's stars from
it through a known shift and rotation (or a wrong or damaged one), and checks
that the fit recovers the known map or refuses with a reason.
"""

import numpy as np

from astrometricslib.pipelines.shared.frame_star_match import fit_frame_to_stack

_FRAME_SIZE = 3000
_STACK_SIZE = 2600
_STACK_STAR_COUNT = 2500


def _stack_stars(seed: int = 3, count: int = _STACK_STAR_COUNT) -> tuple[np.ndarray, np.ndarray]:
    """Make random stack star positions, brightest first.

    Parameters
    ----------
    seed : `int`, optional
        Seed of the random generator.
    count : `int`, optional
        Number of stars.

    Returns
    -------
    x, y : `numpy.ndarray`
        Star positions in the stack's pixel grid.
    """
    rng = np.random.default_rng(seed)
    return rng.uniform(0, _STACK_SIZE, count), rng.uniform(0, _STACK_SIZE, count)


def _truth(angle_degrees: float, shift_x: float, shift_y: float) -> np.ndarray:
    """Build a frame-to-stack map: a rotation about the center, then a shift.

    Parameters
    ----------
    angle_degrees : `float`
        Rotation angle.
    shift_x, shift_y : `float`
        Shift of the frame center in the stack's pixels.

    Returns
    -------
    transform : `numpy.ndarray`
        A 2 by 3 affine map.
    """
    angle = np.deg2rad(angle_degrees)
    rotation = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    center = np.array([(_FRAME_SIZE - 1) / 2.0] * 2)
    translation = np.array([shift_x, shift_y]) + center - rotation @ center
    return np.column_stack([rotation, translation])


def _frame_stars(
    transform: np.ndarray, stack_x: np.ndarray, stack_y: np.ndarray, seed: int = 5
) -> tuple[np.ndarray, np.ndarray]:
    """Derive the frame's detections from the stack stars through a map.

    Stars that land outside the frame are dropped, each position gets 0.1 px
    of noise, and 100 spurious detections are mixed in.

    Parameters
    ----------
    transform : `numpy.ndarray`
        The frame-to-stack map the frame is built with.
    stack_x, stack_y : `numpy.ndarray`
        Stack star positions, brightest first.
    seed : `int`, optional
        Seed of the random generator.

    Returns
    -------
    x, y : `numpy.ndarray`
        Frame star positions, brightest first.
    """
    rng = np.random.default_rng(seed)
    linear = np.linalg.inv(transform[:, :2])
    points = linear @ (np.vstack([stack_x, stack_y]) - transform[:, 2:3])
    inside = (points[0] >= 0) & (points[0] < _FRAME_SIZE) & (points[1] >= 0) & (points[1] < _FRAME_SIZE)
    x = points[0][inside] + rng.normal(0, 0.1, int(inside.sum()))
    y = points[1][inside] + rng.normal(0, 0.1, int(inside.sum()))
    x = np.concatenate([x, rng.uniform(0, _FRAME_SIZE, 100)])
    y = np.concatenate([y, rng.uniform(0, _FRAME_SIZE, 100)])
    order = np.random.default_rng(seed + 1).permutation(x.size)
    # Keep the real stars brighter on average than the spurious ones.
    order = np.argsort(order * np.where(np.arange(x.size) < x.size - 100, 0.5, 1.0))
    return x[order], y[order]


def _corner_error(found: np.ndarray, truth: np.ndarray) -> float:
    """Give the largest corner distance, in pixels, between two maps.

    Parameters
    ----------
    found, truth : `numpy.ndarray`
        The two 2 by 3 maps.

    Returns
    -------
    error : `float`
        The largest corner distance in pixels.
    """
    edge = _FRAME_SIZE - 1.0
    corners = np.array([[0, 0, 1], [edge, 0, 1], [0, edge, 1], [edge, edge, 1]], dtype=float).T
    return float(np.max(np.hypot(*(found @ corners - truth @ corners))))


def test_a_known_shift_and_rotation_is_recovered() -> None:
    """A shift of a few hundred pixels and a small turn come back to 0.1 px."""
    stack_x, stack_y = _stack_stars()
    truth = _truth(0.7, -195.0, 40.0)
    frame_x, frame_y = _frame_stars(truth, stack_x, stack_y)
    result = fit_frame_to_stack(frame_x, frame_y, stack_x, stack_y, _FRAME_SIZE, _FRAME_SIZE)
    assert result.reason is None
    assert result.transform is not None
    assert _corner_error(result.transform, truth) < 0.1


def test_a_half_turn_is_recovered() -> None:
    """A half turn (a mount flip) is fitted without a first guess."""
    stack_x, stack_y = _stack_stars()
    truth = _truth(180.4, 25.0, -60.0)
    frame_x, frame_y = _frame_stars(truth, stack_x, stack_y)
    result = fit_frame_to_stack(frame_x, frame_y, stack_x, stack_y, _FRAME_SIZE, _FRAME_SIZE)
    assert result.transform is not None
    assert _corner_error(result.transform, truth) < 0.1


def test_a_wrong_lock_in_a_crowded_field_is_refused() -> None:
    """Frame stars unrelated to a crowded stack list give no fit."""
    stack_x, stack_y = _stack_stars(count=8000)
    rng = np.random.default_rng(11)
    frame_x = rng.uniform(0, _FRAME_SIZE, 600)
    frame_y = rng.uniform(0, _FRAME_SIZE, 600)
    result = fit_frame_to_stack(frame_x, frame_y, stack_x, stack_y, _FRAME_SIZE, _FRAME_SIZE)
    assert result.transform is None
    assert result.reason is not None


def test_too_few_stars_are_refused() -> None:
    """Ten frame stars are too few to match, and the reason says so."""
    stack_x, stack_y = _stack_stars()
    result = fit_frame_to_stack(stack_x[:10], stack_y[:10], stack_x, stack_y, _FRAME_SIZE, _FRAME_SIZE)
    assert result.transform is None
    assert result.reason is not None
    assert "too few stars" in result.reason


def test_a_sheared_map_is_refused() -> None:
    """A frame with 1% shear between its axes is refused."""
    stack_x, stack_y = _stack_stars()
    truth = _truth(0.0, 10.0, 10.0)
    truth[:, :2] = truth[:, :2] @ np.array([[1.0, 0.01], [0.0, 1.0]])
    frame_x, frame_y = _frame_stars(truth, stack_x, stack_y)
    result = fit_frame_to_stack(frame_x, frame_y, stack_x, stack_y, _FRAME_SIZE, _FRAME_SIZE)
    assert result.transform is None
    assert result.reason is not None
    assert "sheared" in result.reason or "scale" in result.reason


def test_matches_in_too_few_quadrants_are_refused() -> None:
    """Matches that lie in one corner of the frame are refused."""
    stack_x, stack_y = _stack_stars()
    truth = _truth(0.0, 0.0, 0.0)
    frame_x, frame_y = _frame_stars(truth, stack_x, stack_y)
    corner = (frame_x < 0.4 * _FRAME_SIZE) & (frame_y < 0.4 * _FRAME_SIZE)
    result = fit_frame_to_stack(frame_x[corner], frame_y[corner], stack_x, stack_y, _FRAME_SIZE, _FRAME_SIZE)
    assert result.transform is None
    assert result.reason is not None
