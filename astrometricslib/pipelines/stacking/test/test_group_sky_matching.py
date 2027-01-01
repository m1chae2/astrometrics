"""Purpose: Unit tests for matching the sky background of exposure groups.

Description: Two group stacks of one field carry different sky backgrounds
(a different level in each color channel and a different tilt). When a
shifted group covers only part of the frame, the combined image must not
step in level or color where its coverage starts, and must not darken next
to that edge. These tests build two synthetic color groups with different
sky, one shifted so it covers only part of the frame, and measure the
combined image on both sides of the coverage edge.

The later tests use a sky that a tilted plane cannot follow (a dark band
that bends), a group turned against the other, and a faint extended source
that both groups hold. They check that the step goes away, that the source
keeps its light, that the sky of a single group is never flattened, and which
group's sky is kept.
"""

import numpy as np
from scipy.ndimage import binary_dilation, binary_erosion, gaussian_filter

from astrometricslib.pipelines.stacking.processing.group_combination import combine_exposure_group_images
from astrometricslib.pipelines.stacking.processing.group_sky_matching import (
    choose_sky_group,
    evaluate_sky_plane,
    fit_sky_plane,
    fit_sky_surface,
    match_sky_to_reference,
)

ROWS = 512
COLUMNS = 384
# The shifted group covers rows from this one down.
EDGE_ROW = 160
# Stack pixels are fractions of full scale, so a 300 s stack must stay below 1.
# Every per-second value below is multiplied by this to keep it there.
UNIT = 1e-3
NOISE = 0.0004 * UNIT
# Frame noises that make the 180 s group, which covers the whole frame, the
# heavier one, so it is the reference the other group is moved onto.
FRAME_NOISES = [1.0, 3.0]
# The side of the square frames of the curved-sky tests: 16 blocks of 64.
SIDE = 1024
# Middle of the faint extended source of those tests, and how far it is summed.
SOURCE_RADIUS = 110


def _scene(random_generator: np.random.Generator) -> np.ndarray:
    """Make a smooth nebula-like signal with stars, in three color channels.

    Parameters
    ----------
    random_generator : `numpy.random.Generator`
        The source of the faint structure.

    Returns
    -------
    scene : `numpy.ndarray`
        A color image (channels first) of the signal alone.
    """
    rows, columns = np.mgrid[0:ROWS, 0:COLUMNS]
    blob = np.exp(-(((rows - 440) / 90.0) ** 2 + ((columns - 200) / 70.0) ** 2))
    scene = UNIT * np.stack([0.03 * blob, 0.05 * blob, 0.04 * blob])
    stars = np.zeros((ROWS, COLUMNS))
    for _ in range(150):
        row, column = random_generator.integers(20, ROWS - 20), random_generator.integers(20, COLUMNS - 20)
        stars[row, column] = random_generator.uniform(0.05, 0.3)
    # A Gaussian of width 2 pixels has a peak of 1 / (2 pi 2^2), about 1/25, of
    # its total, so 25 times the total gives each star the peak chosen above.
    stars = 25.0 * gaussian_filter(stars, 2.0)
    return scene + UNIT * stars[None]


def _sky(levels: tuple[float, float, float], row_slope: float, column_slope: float) -> np.ndarray:
    """Make a tilted sky background with its own level in each color channel.

    Parameters
    ----------
    levels : `tuple` [`float`, `float`, `float`]
        The sky level of each channel at the image center.
    row_slope : `float`
        How much the sky changes per row.
    column_slope : `float`
        How much the sky changes per column.

    Returns
    -------
    sky : `numpy.ndarray`
        A color image (channels first) of the sky alone.
    """
    rows, columns = np.mgrid[0:ROWS, 0:COLUMNS]
    tilt = row_slope * (rows - ROWS / 2.0) + column_slope * (columns - COLUMNS / 2.0)
    return UNIT * np.stack([level + tilt for level in levels])


def _two_groups() -> tuple[list[np.ndarray], list[np.ndarray], np.ndarray]:
    """Build the two groups, in counts, and their covered masks.

    Returns
    -------
    images : `list` [`numpy.ndarray`]
        The 180 s reference group and the 300 s group, which has its own
        sky and only the rows from `EDGE_ROW` down.
    covered : `list` [`numpy.ndarray`]
        The covered mask of each group.
    truth : `numpy.ndarray`
        The signal and sky of the reference group, per second.
    """
    random_generator = np.random.default_rng(7)
    scene = _scene(random_generator)
    reference_sky = _sky((0.002, 0.004, 0.003), 2e-6, -1e-6)
    other_sky = _sky((0.0035, 0.0085, 0.0041), -3e-6, 2e-6)
    noise = [random_generator.normal(0.0, NOISE, scene.shape) for _ in range(2)]
    reference = (scene + reference_sky + noise[0]) * 180.0
    other_per_second = scene + other_sky + noise[1]
    other = other_per_second * 300.0
    other_covered = np.zeros((ROWS, COLUMNS), dtype=bool)
    other_covered[EDGE_ROW:] = True
    other = np.where(other_covered[None], other, 0.0)
    return [reference, other], [np.ones((ROWS, COLUMNS), dtype=bool), other_covered], scene + reference_sky


def test_a_plane_is_recovered_from_a_difference_with_a_bright_object() -> None:
    """A tilted offset is fitted even with a bright object in it."""
    rows, columns = np.mgrid[0:ROWS, 0:COLUMNS]
    difference = 0.01 + 1e-5 * (rows - ROWS / 2.0) - 2e-5 * (columns - COLUMNS / 2.0)
    difference[100:180, 100:180] += 1.0
    plane = fit_sky_plane(difference, np.ones((ROWS, COLUMNS), dtype=bool))
    assert plane is not None
    assert np.allclose(plane, [0.01, 1e-5, -2e-5], atol=2e-4)
    assert evaluate_sky_plane(plane, (ROWS, COLUMNS)).shape == (ROWS, COLUMNS)


def test_no_plane_is_fitted_when_the_groups_barely_overlap() -> None:
    """Too few usable blocks give no plane and an unchanged image."""
    valid = np.zeros((ROWS, COLUMNS), dtype=bool)
    valid[:32, :32] = True
    assert fit_sky_plane(np.ones((ROWS, COLUMNS)), valid) is None
    image = np.full((ROWS, COLUMNS), 2.0)
    matched, fitted = match_sky_to_reference(image, np.zeros((ROWS, COLUMNS)), valid)
    assert not fitted
    assert np.array_equal(matched, image)


def test_the_combined_image_has_no_step_where_the_shifted_group_starts() -> None:
    """The level is the same on both sides of the coverage edge."""
    images, covered, truth = _two_groups()
    combined = combine_exposure_group_images(
        images, [180.0, 300.0], [10, 10], frame_noises=FRAME_NOISES, covered_masks=covered
    ).image
    per_second = combined / 240.0
    # Compare the band just above the coverage edge with the band just below
    # it, after removing the true signal and sky of the reference group.
    error = per_second - truth
    above = error[:, EDGE_ROW - 60 : EDGE_ROW - 6, 40:-40]
    below = error[:, EDGE_ROW + 6 : EDGE_ROW + 60, 40:-40]
    for channel in range(3):
        step = abs(float(np.median(below[channel])) - float(np.median(above[channel])))
        assert step < 0.25 * NOISE, f"channel {channel} steps by {step}"


def test_the_combined_image_has_no_dark_band_next_to_the_edge() -> None:
    """The first rows of the shifted group are not darker than later rows."""
    images, covered, truth = _two_groups()
    combined = combine_exposure_group_images(
        images, [180.0, 300.0], [10, 10], frame_noises=FRAME_NOISES, covered_masks=covered
    ).image
    error = combined / 240.0 - truth
    for channel in range(3):
        near = float(np.median(error[channel, EDGE_ROW : EDGE_ROW + 20, 40:-40]))
        far = float(np.median(error[channel, EDGE_ROW + 40 : EDGE_ROW + 80, 40:-40]))
        assert near > far - 0.25 * NOISE


def _curved_band() -> np.ndarray:
    """Make a dark band that bends across the frame.

    Returns
    -------
    band : `numpy.ndarray`
        A sky per second that a tilted plane cannot follow, 2-D.
    """
    rows, columns = (np.mgrid[0:SIDE, 0:SIDE] - SIDE / 2.0) / SIDE
    distance = columns - 0.2 + 0.8 * rows**2
    return -0.002 * UNIT * np.exp(-((distance / 0.35) ** 2))


def _turned_square(degrees: float, half_side: float) -> np.ndarray:
    """Mark a square turned about the middle of the frame.

    Parameters
    ----------
    degrees : `float`
        The turn.
    half_side : `float`
        Half the side of the square, in pixels.

    Returns
    -------
    covered : `numpy.ndarray`
        `True` inside the turned square.
    """
    rows, columns = np.mgrid[0:SIDE, 0:SIDE] - SIDE / 2.0
    cosine, sine = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    along = cosine * rows + sine * columns
    across = cosine * columns - sine * rows
    return (np.abs(along) <= half_side) & (np.abs(across) <= half_side)


def _faint_source() -> np.ndarray:
    """Make a faint extended source in the middle of the frame.

    Returns
    -------
    source : `numpy.ndarray`
        A broad, faint Gaussian per second, 2-D.
    """
    rows, columns = np.mgrid[0:SIDE, 0:SIDE] - SIDE / 2.0
    return 0.0015 * UNIT * np.exp(-(rows**2 + columns**2) / (2 * 40.0**2))


def _curved_groups(band_on_turned: bool = False) -> tuple[list[np.ndarray], list[np.ndarray], np.ndarray]:
    """Build a full group and a group turned 15 degrees, one of them uneven.

    Parameters
    ----------
    band_on_turned : `bool`, optional
        Which group has the bending band in its sky: the turned one, or (the
        default) the full one. The other group's sky is even but tilted.

    Returns
    -------
    images : `list` [`numpy.ndarray`]
        The 180 s group, which covers the frame and has the most weight, and
        the 300 s group, which was turned.
    covered : `list` [`numpy.ndarray`]
        The covered mask of each group.
    even_truth : `numpy.ndarray`
        The source and sky of the even group, per second.
    """
    random_generator = np.random.default_rng(11)
    stars = np.zeros((SIDE, SIDE))
    for _ in range(250):
        row, column = random_generator.integers(10, SIDE - 10, size=2)
        stars[row, column] = random_generator.uniform(0.05, 0.3)
    scene = _faint_source() + UNIT * 25.0 * gaussian_filter(stars, 2.0)
    rows, columns = np.mgrid[0:SIDE, 0:SIDE] - SIDE / 2.0
    skies = [UNIT * (0.004 + 1e-6 * rows), UNIT * (0.006 - 5e-7 * columns)]
    uneven = 1 if band_on_turned else 0
    truth = scene + skies[1 - uneven]
    skies[uneven] = skies[uneven] + _curved_band()
    noise = [random_generator.normal(0.0, NOISE, (SIDE, SIDE)) for _ in range(2)]
    turned = _turned_square(15.0, SIDE * 0.42)
    full = (scene + skies[0] + noise[0]) * 180.0
    part = np.where(turned, (scene + skies[1] + noise[1]) * 300.0, 0.0)
    return [full, part], [np.ones((SIDE, SIDE), dtype=bool), turned], truth


def _combine_curved_groups(band_on_turned: bool = False) -> tuple[np.ndarray, int, np.ndarray, np.ndarray]:
    """Combine the two curved-sky groups.

    Parameters
    ----------
    band_on_turned : `bool`, optional
        Which group has the bending band in its sky (see `_curved_groups`).

    Returns
    -------
    error : `numpy.ndarray`
        The combined image per second less the even group's source and sky,
        less its median over the shared area (the overall level is free).
    sky_index : `int`
        The group whose sky was kept.
    covered : `numpy.ndarray`
        The covered mask of the turned group.
    per_second : `numpy.ndarray`
        The combined image per second.
    """
    images, covered, truth = _curved_groups(band_on_turned)
    combined = combine_exposure_group_images(
        images, [180.0, 300.0], [10, 10], frame_noises=FRAME_NOISES, covered_masks=covered
    )
    per_second = combined.image / 240.0
    error = per_second - truth
    return error - np.median(error[covered[1]]), combined.sky_reference_index, covered[1], per_second


def _worst_step(error: np.ndarray, turned: np.ndarray) -> float:
    """Measure the largest step across the edge of the turned group.

    The strips just inside and just outside the edge are compared piece by
    piece around the frame, so steps of opposite signs cannot cancel.

    Parameters
    ----------
    error : `numpy.ndarray`
        The combined image less what it should show.
    turned : `numpy.ndarray`
        The covered mask of the turned group.

    Returns
    -------
    step : `float`
        The largest difference between the medians of the two strips.
    """
    inside = turned & ~binary_erosion(turned, iterations=30)
    outside = binary_dilation(turned, iterations=30) & ~turned
    rows, columns = np.mgrid[0:SIDE, 0:SIDE] - SIDE / 2.0
    sector = np.digitize(np.arctan2(rows, columns), np.linspace(-np.pi, np.pi, 13))
    steps = []
    for piece in range(1, 13):
        within = np.median(error[inside & (sector == piece)])
        beyond = np.median(error[outside & (sector == piece)])
        steps.append(abs(float(within - beyond)))
    return max(steps)


def test_an_even_turned_groups_sky_replaces_an_uneven_heavier_one() -> None:
    """The band of the heavier group is gone where both groups look."""
    error, sky_index, turned, _per_second = _combine_curved_groups()
    assert sky_index == 1
    assert float(np.std(gaussian_filter(error, 20)[turned])) < 0.35 * NOISE


def test_an_uneven_turned_group_leaves_no_step() -> None:
    """A band in the turned group alone leaves no step at its edge."""
    error, sky_index, turned, _per_second = _combine_curved_groups(band_on_turned=True)
    assert sky_index == 0
    step = _worst_step(error, turned)
    assert step < 0.35 * NOISE, f"the combined image steps by {step}"
    assert float(np.std(gaussian_filter(error, 20)[turned])) < 0.15 * NOISE


def test_a_source_both_groups_hold_keeps_its_light() -> None:
    """Matching the sky takes nothing from a faint extended source."""
    _error, _sky_index, _turned, per_second = _combine_curved_groups()
    rows, columns = np.mgrid[0:SIDE, 0:SIDE] - SIDE / 2.0
    radius = np.hypot(rows, columns)
    inside = radius < SOURCE_RADIUS
    around = (radius > 1.3 * SOURCE_RADIUS) & (radius < 1.6 * SOURCE_RADIUS)
    sky = UNIT * -5e-7 * columns
    flat = per_second - sky
    # Stars lift single pixels, so compare the middle values ring by ring.
    edges = np.arange(0, SOURCE_RADIUS + 1, 10)
    measured = sum(
        (np.median(flat[(radius >= low) & (radius < low + 10)]) - np.median(flat[around]))
        * ((radius >= low) & (radius < low + 10)).sum()
        for low in edges[:-1]
    )
    source = _faint_source()
    expected = float(source[inside].sum() - np.median(source[around]) * inside.sum())
    assert abs(measured / expected - 1.0) < 0.05


def test_one_group_alone_keeps_its_own_sky() -> None:
    """A single uneven group is not flattened."""
    images, covered, _truth = _curved_groups()
    combined = combine_exposure_group_images([images[0]], [180.0], [10], covered_masks=[covered[0]]).image
    assert np.allclose(combined, images[0].astype(np.float32), rtol=1e-5, atol=1e-9)


def test_a_nebula_both_groups_hold_is_not_flattened() -> None:
    """Structure in both groups stays, and does not decide the sky group."""
    random_generator = np.random.default_rng(3)
    rows, columns = np.mgrid[0:SIDE, 0:SIDE]
    nebula = UNIT * 0.02 * gaussian_filter(random_generator.normal(0.0, 1.0, (SIDE, SIDE)), 60) * 100
    tilt = UNIT * 1e-6 * (rows - columns)
    noise = [random_generator.normal(0.0, NOISE, (SIDE, SIDE)) for _ in range(2)]
    base = UNIT * 0.02 + nebula
    images = [(base + noise[0]) * 180.0, (base + UNIT * 0.001 + tilt + noise[1]) * 300.0]
    combined = combine_exposure_group_images(images, [180.0, 300.0], [10, 10], frame_noises=FRAME_NOISES)
    assert combined.sky_reference_index == combined.reference_index == 0
    error = combined.image / 240.0 - base
    assert float(np.std(gaussian_filter(error - np.median(error), 20))) < 0.1 * NOISE


def test_a_curved_difference_is_followed() -> None:
    """The sky surface follows a bending band that a plane cannot."""
    band = _curved_band()
    valid = np.ones((SIDE, SIDE), dtype=bool)
    surface = fit_sky_surface(band, valid)
    plane = fit_sky_plane(band, valid)
    assert surface is not None and plane is not None
    left_by_plane = float(np.std(band - evaluate_sky_plane(plane, band.shape)))
    assert float(np.std(band - surface)) < 0.25 * left_by_plane


def test_the_sky_surface_does_not_run_away_outside_the_shared_area() -> None:
    """Beyond the shared area the curved part is held at its edge value."""
    difference = _curved_band()
    valid = np.zeros((SIDE, SIDE), dtype=bool)
    valid[:, : SIDE // 2] = True
    surface = fit_sky_surface(difference, valid)
    plane = fit_sky_plane(difference, valid)
    assert surface is not None and plane is not None
    flat = evaluate_sky_plane(plane, difference.shape)
    curved = surface - flat
    seen = float(np.abs(difference - flat)[valid].max())
    assert float(np.abs(curved).max()) <= seen
    # Two blocks past the shared area the curved part no longer changes.
    assert float(np.ptp(curved[:, SIDE // 2 + 128 :], axis=1).max()) < 0.01 * seen


def test_a_small_shared_area_keeps_the_plane_alone() -> None:
    """With little overlap the surface is the plane, and with none nothing."""
    difference = _curved_band()
    valid = np.zeros((SIDE, SIDE), dtype=bool)
    valid[:128] = True
    surface = fit_sky_surface(difference, valid)
    plane = fit_sky_plane(difference, valid)
    assert surface is not None and plane is not None
    assert np.array_equal(surface, evaluate_sky_plane(plane, difference.shape))
    assert fit_sky_surface(difference, np.zeros((SIDE, SIDE), dtype=bool)) is None


def test_only_a_clearly_smoother_sky_replaces_the_heaviest_groups() -> None:
    """A tilt or a small cover decides nothing; a much smoother sky does."""
    random_generator = np.random.default_rng(5)
    rows, _columns = np.mgrid[0:SIDE, 0:SIDE]
    noise = [random_generator.normal(0.0, NOISE, (SIDE, SIDE)) for _ in range(2)]
    everywhere = [np.ones((SIDE, SIDE), dtype=bool)] * 2
    uneven = UNIT * 0.004 + _curved_band() + noise[0]
    smooth = UNIT * (0.004 + 1e-6 * rows) + noise[1]
    assert choose_sky_group([uneven, smooth], everywhere, [1], 0) == 1
    assert choose_sky_group([smooth, uneven], everywhere, [1], 0) == 0
    flat = UNIT * 0.004 + noise[0]
    assert choose_sky_group([flat, smooth], everywhere, [1], 0) == 0
    corner = np.zeros((SIDE, SIDE), dtype=bool)
    corner[:256, :256] = True
    assert choose_sky_group([uneven, smooth], [everywhere[0], corner], [1], 0) == 0
