"""Purpose: Unit tests for keeping bright neighbors out of the sky bands.

Applies to the spectral extraction pipeline.

Description: A bright star's trail that runs through a spectrum's sky band
lifts the sky level and spoils the faint star's spectrum. The extractor
leaves the pixels of such neighbors out of the bands (`sky_neighbor_mask`).
These tests build synthetic frames with a known sky and check that a bright
neighbor 9 pixels away leaves the sky level unbiased, that a neighbor below
the brightness gate changes nothing, that a neighbor covering both bands
falls back to the unmasked sky and is counted, that the target's own trail is
never left out, that the ends of a trail are the ends of the mask, that a
tilted dispersion and the two image orientations agree, that a brighter
neighbor gets a wider strip, and that a pool of workers gives the same
spectra and counts as one process, that the mask is off by default and then
gives the sky of no mask, and that the raster of the frame gives the same
covered pixels as the one-line form for random fields.
"""

import copy
import math
from types import SimpleNamespace

import numpy as np
import pytest

from astrometricslib.foundation.parameters import resolve
from astrometricslib.pipelines.spectroscopy.pre_processing import sky_neighbor_mask
from astrometricslib.pipelines.spectroscopy.pre_processing.sky_neighbor_mask import (
    SKY_MASKED_FRACTION_LIMIT,
    SKY_NEIGHBOR_MASK_MARGIN_PX,
    SKY_NEIGHBOR_MINIMUM_TRAIL_SIGNAL_TO_NOISE,
    SKY_NEIGHBOR_WING_POWER,
    NeighborTrails,
    build_neighbor_trails,
    peak_over_noise,
    wing_half_width_px,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectrum_extractor import (
    SKY_MODE_SINGLE_BAND,
    SKY_MODE_UPPER_BAND_CONTAMINATED,
    SpectrumExtractor,
    measure_sky,
    sky_band_ranges,
)
from astrometricslib.pipelines.spectroscopy.test.straight_box import read_straight_box
from astrometricslib.pipelines.spectroscopy.test.test_parallel_star_extraction import (
    _ArrayImage,
    _build_pipeline,
    _image_with_trails,
    _placements,
)

IMAGE_HEIGHT_PX = 120
IMAGE_WIDTH_PX = 420
TARGET_ROW_PX = 60
BOX_HALF_WIDTH_PX = 4
SKY_PEDESTAL = 100.0
PIXEL_NOISE = 4.0
TRAIL_WIDTH_PX = 4.0
BOX_COUNT = 40.0
FIRST_ORDER_OFFSET_PX = 20.0
TRAIL_LENGTH_PX = 300.0
HORIZONTAL_VECTOR = (1.0, 0.0)


def _trail_signal_to_noise_for(peak_ratio: float) -> float:
    """Give the trail signal-to-noise ratio that has a given peak over noise.

    Parameters
    ----------
    peak_ratio : `float`
        The wanted peak of the trail over the noise of one pixel.

    Returns
    -------
    signal_to_noise : `float`
        The ratio that `peak_over_noise` turns into `peak_ratio`.
    """
    return peak_ratio / peak_over_noise(1.0, TRAIL_WIDTH_PX, BOX_HALF_WIDTH_PX, BOX_COUNT)


def _neighbors(
    placed: list[tuple[tuple[float, float], float | None]],
    vector: tuple[float, float] = HORIZONTAL_VECTOR,
    offset_px: float = FIRST_ORDER_OFFSET_PX,
    length_px: float = TRAIL_LENGTH_PX,
) -> NeighborTrails | None:
    """Build the neighbors the way the pipeline does, for the synthetic setup.

    Parameters
    ----------
    placed : `list` [`tuple`]
        Each neighbor's zero order and trail signal-to-noise ratio.
    vector : `tuple` [`float`, `float`], optional
        The dispersion vector.
    offset_px, length_px : `float`, optional
        Where the first order starts and how long it is.

    Returns
    -------
    neighbors : `NeighborTrails` or `None`
        What `build_neighbor_trails` gives.
    """
    return build_neighbor_trails(
        placed, vector, offset_px, length_px, (0.0, 0.0), BOX_HALF_WIDTH_PX, BOX_COUNT, TRAIL_WIDTH_PX
    )


def _moffat_trail_image(
    neighbor_row: float, peak_ratio: float, noise_seed: int = 3, neighbor_present: bool = True
) -> np.ndarray:
    """Draw flat sky with noise and a horizontal neighbor trail with a wing.

    The trail's cross-section is the Moffat profile the mask is sized with.

    Parameters
    ----------
    neighbor_row : `float`
        The row the neighbor's trail runs along.
    peak_ratio : `float`
        The neighbor's peak over the pixel noise.
    noise_seed : `int`, optional
        The seed of the noise.
    neighbor_present : `bool`, optional
        `False` to draw the sky alone.

    Returns
    -------
    data : `numpy.ndarray`
        The image.
    """
    rng = np.random.default_rng(noise_seed)
    data = rng.normal(SKY_PEDESTAL, PIXEL_NOISE, (IMAGE_HEIGHT_PX, IMAGE_WIDTH_PX))
    if neighbor_present:
        power = float(resolve(SKY_NEIGHBOR_WING_POWER).value)
        scale = TRAIL_WIDTH_PX / (2.0 * math.sqrt(2.0 ** (1.0 / power) - 1.0))
        rows = np.arange(IMAGE_HEIGHT_PX)[:, None]
        profile = peak_ratio * PIXEL_NOISE * (1.0 + ((rows - neighbor_row) / scale) ** 2) ** -power
        data[:, int(FIRST_ORDER_OFFSET_PX) + 30 : int(FIRST_ORDER_OFFSET_PX + TRAIL_LENGTH_PX) + 30] += (
            profile
        )
    return data


def test_the_gate_and_shape_constants_are_declared_as_partly_measured() -> None:
    """Verify the gate carries its status and the targets it came from."""
    assert SKY_NEIGHBOR_MINIMUM_TRAIL_SIGNAL_TO_NOISE.default == pytest.approx(300.0)
    assert SKY_NEIGHBOR_MINIMUM_TRAIL_SIGNAL_TO_NOISE.status.value == "Partly measured"
    assert set(SKY_NEIGHBOR_MINIMUM_TRAIL_SIGNAL_TO_NOISE.measured_on) >= {
        "Albireo",
        "M 27",
        "Navi",
        "M 57",
        "Deneb",
        "2026-12-18",
    }
    for parameter in (SKY_NEIGHBOR_MASK_MARGIN_PX, SKY_NEIGHBOR_WING_POWER, SKY_MASKED_FRACTION_LIMIT):
        assert parameter.status.value == "Design estimate"


def test_a_bright_neighbor_nine_pixels_away_leaves_the_sky_unbiased() -> None:
    """Verify the masked sky matches the pedestal with a wing in a band."""
    # A neighbor just above the gate: its wing is a smooth glow across the
    # near band that the two-band test alone does not always catch.
    signal_to_noise = 400.0
    peak_ratio = peak_over_noise(signal_to_noise, TRAIL_WIDTH_PX, BOX_HALF_WIDTH_PX, BOX_COUNT)
    data = _moffat_trail_image(TARGET_ROW_PX + 9, peak_ratio)
    # The neighbor's zero order is 30 px before the start of its trail.
    neighbors = _neighbors([((30.0, TARGET_ROW_PX + 9.0), signal_to_noise)])
    assert neighbors is not None
    extractor = SpectrumExtractor(radius=BOX_HALF_WIDTH_PX, neighbor_trails=neighbors)
    plain = SpectrumExtractor(radius=BOX_HALF_WIDTH_PX)
    image = SimpleNamespace(data=data)

    start = (60.0, float(TARGET_ROW_PX))
    read_straight_box(extractor, image, start, np.array(HORIZONTAL_VECTOR), 200)
    read_straight_box(plain, image, start, np.array(HORIZONTAL_VECTOR), 200)

    # The sky level read at each of those columns, against the true pedestal.
    # (The reading box itself holds the neighbor's wing, which is not sky.)
    masked_levels = []
    plain_levels = []
    for column in range(60, 260):
        blocked = neighbors.blocked_intervals(True, column, TARGET_ROW_PX, BOX_HALF_WIDTH_PX)
        masked_levels.append(
            measure_sky(data[:, column], TARGET_ROW_PX, BOX_HALF_WIDTH_PX, blocked_intervals=blocked)
        )
        plain_levels.append(measure_sky(data[:, column], TARGET_ROW_PX, BOX_HALF_WIDTH_PX))
    masked_error = float(np.mean([sky.level_per_pixel for sky in masked_levels])) - SKY_PEDESTAL
    plain_error = float(np.mean([sky.level_per_pixel for sky in plain_levels])) - SKY_PEDESTAL
    # Without the mask the glow lifts the sky by most of a pixel's noise
    # (4 ADU); with it, what is left is the far tail of the wing.
    assert plain_error > 2.0
    assert abs(masked_error) < 1.0
    assert {sky.mode for sky in masked_levels} == {SKY_MODE_SINGLE_BAND}
    assert all(sky.dropped_band_count == 1 for sky in masked_levels)
    assert extractor.last_diagnostics.sky_mode_counts == {SKY_MODE_SINGLE_BAND: 200}
    assert plain.last_diagnostics.sky_mode_counts.get(SKY_MODE_UPPER_BAND_CONTAMINATED, 0) > 0
    assert plain.last_diagnostics.sky_mask_counts == {}
    counts = extractor.last_diagnostics.sky_mask_counts
    assert counts["masked_reads"] == 200
    assert counts["dropped_band_reads"] == 200
    assert counts["fallback_reads"] == 0
    assert 0 < counts["masked_pixels"] <= counts["band_pixels"]


def test_a_neighbor_below_the_gate_gives_the_output_of_no_mask() -> None:
    """Verify a faint neighbor changes no reading."""
    data = _moffat_trail_image(TARGET_ROW_PX + 9, 100.0)
    gate = float(resolve(SKY_NEIGHBOR_MINIMUM_TRAIL_SIGNAL_TO_NOISE).value)
    below = _neighbors([((30.0, TARGET_ROW_PX + 9.0), gate - 1.0)])
    assert below is None

    image = SimpleNamespace(data=data)
    start = (60.0, float(TARGET_ROW_PX))
    with_none = SpectrumExtractor(radius=BOX_HALF_WIDTH_PX, neighbor_trails=below)
    without = SpectrumExtractor(radius=BOX_HALF_WIDTH_PX)
    assert np.array_equal(
        read_straight_box(with_none, image, start, np.array(HORIZONTAL_VECTOR), 200),
        read_straight_box(without, image, start, np.array(HORIZONTAL_VECTOR), 200),
    )
    assert with_none.last_diagnostics.as_dict() == without.last_diagnostics.as_dict()

    # A bright neighbor far from the bands leaves every reading as it was.
    far = _neighbors([((30.0, TARGET_ROW_PX + 80.0), 5000.0)])
    assert far is not None
    far_extractor = SpectrumExtractor(radius=BOX_HALF_WIDTH_PX, neighbor_trails=far)
    assert np.array_equal(
        read_straight_box(far_extractor, image, start, np.array(HORIZONTAL_VECTOR), 200),
        read_straight_box(without, image, start, np.array(HORIZONTAL_VECTOR), 200),
    )
    assert far_extractor.last_diagnostics.sky_mask_counts["masked_reads"] == 0
    assert far_extractor.last_diagnostics.sky_mode_counts == without.last_diagnostics.sky_mode_counts


def test_a_neighbor_covering_both_bands_falls_back_and_is_counted() -> None:
    """Verify the unmasked sky is used, and counted, if both bands go."""
    data = _moffat_trail_image(TARGET_ROW_PX + 6, 100.0)
    neighbors = _neighbors([((30.0, TARGET_ROW_PX + 6.0), 6000.0)])
    assert neighbors is not None
    assert neighbors.half_widths_px[0] > 30.0
    image = SimpleNamespace(data=data)
    start = (60.0, float(TARGET_ROW_PX))
    masked = SpectrumExtractor(radius=BOX_HALF_WIDTH_PX, neighbor_trails=neighbors)
    plain = SpectrumExtractor(radius=BOX_HALF_WIDTH_PX)

    masked_profile = read_straight_box(masked, image, start, np.array(HORIZONTAL_VECTOR), 150)
    plain_profile = read_straight_box(plain, image, start, np.array(HORIZONTAL_VECTOR), 150)

    assert np.array_equal(masked_profile, plain_profile)
    assert masked.last_diagnostics.sky_mode_counts == plain.last_diagnostics.sky_mode_counts
    counts = masked.last_diagnostics.sky_mask_counts
    assert counts["fallback_reads"] == 150
    assert counts["dropped_band_reads"] == 150
    assert not np.isnan(masked_profile).any()


def test_a_band_with_too_few_pixels_left_is_dropped() -> None:
    """Verify a band too masked, or with under four pixels left, is dropped."""
    line = np.full(80, SKY_PEDESTAL)
    (lower_start, lower_end), (upper_start, upper_end) = sky_band_ranges(80, 40, BOX_HALF_WIDTH_PX)
    # Leave 3 of the upper band's pixels: dropped for being too few.
    intervals = np.array([[upper_start, upper_end - 4.0]])
    measurement = measure_sky(line, 40, BOX_HALF_WIDTH_PX, blocked_intervals=intervals)
    assert measurement.mode == SKY_MODE_SINGLE_BAND
    assert measurement.dropped_band_count == 1
    assert not measurement.used_unmasked_fallback
    assert measurement.masked_pixel_count == upper_end - upper_start - 3
    # Leave 2 of 10 in the lower band and all of the upper band: both dropped.
    intervals = np.array([[lower_start, lower_end - 3.0], [upper_start, upper_end]])
    measurement = measure_sky(line, 40, BOX_HALF_WIDTH_PX, blocked_intervals=intervals)
    assert measurement.used_unmasked_fallback
    assert measurement.dropped_band_count == 2
    # Four of ten left is used; three of ten is not (the 80 percent limit
    # matters only for bands wider than the four-pixel minimum allows).
    band_size = lower_end - lower_start
    assert band_size == 10
    for masked, expected_dropped in ((6, 0), (7, 1)):
        intervals = np.array([[lower_start, lower_start + masked - 1.0]])
        measurement = measure_sky(line, 40, BOX_HALF_WIDTH_PX, blocked_intervals=intervals)
        assert measurement.dropped_band_count == expected_dropped


def test_the_target_own_trail_is_never_left_out() -> None:
    """Verify a trail inside the target's box, or on its streak, is skipped."""
    column = 200
    on_streak = _neighbors([((30.0, TARGET_ROW_PX + 2.0), 6000.0)])
    assert on_streak is not None
    assert on_streak.blocked_intervals(True, column, TARGET_ROW_PX, BOX_HALF_WIDTH_PX).shape == (0, 2)
    # The same star one pixel past the box edge is a neighbor.
    just_outside = _neighbors([((30.0, TARGET_ROW_PX + BOX_HALF_WIDTH_PX + 1.0), 6000.0)])
    assert just_outside is not None
    assert just_outside.blocked_intervals(True, column, TARGET_ROW_PX, BOX_HALF_WIDTH_PX).shape == (1, 2)
    # The target's own zero order and negative first order lie on its own
    # streak, on the other side of the zero order from the positive trail
    # that is read, so they are skipped like its positive first order.
    own_zero_order = _neighbors([((200.0, float(TARGET_ROW_PX)), 6000.0)])
    assert own_zero_order is not None
    for line in (150, 200, 250, 60):
        assert own_zero_order.blocked_intervals(True, line, TARGET_ROW_PX, BOX_HALF_WIDTH_PX).shape == (0, 2)

    # The reading box is not touched: every reading is the same.
    data = _moffat_trail_image(TARGET_ROW_PX + 2, 100.0)
    image = SimpleNamespace(data=data)
    start = (60.0, float(TARGET_ROW_PX))
    masked = SpectrumExtractor(radius=BOX_HALF_WIDTH_PX, neighbor_trails=on_streak)
    plain = SpectrumExtractor(radius=BOX_HALF_WIDTH_PX)
    assert np.array_equal(
        read_straight_box(masked, image, start, np.array(HORIZONTAL_VECTOR), 100),
        read_straight_box(plain, image, start, np.array(HORIZONTAL_VECTOR), 100),
    )
    assert masked.last_diagnostics.sky_mask_counts["masked_reads"] == 0


def test_the_mask_edges_are_the_ends_of_the_trails_and_the_zero_order() -> None:
    """Verify the first column covered and the first not, at each end."""
    row = TARGET_ROW_PX + 15.0
    neighbors = _neighbors([((200.0, row), 400.0)], length_px=100.0)
    assert neighbors is not None
    half_width = max(float(neighbors.half_widths_px[0]), BOX_HALF_WIDTH_PX + neighbors.margin_px)
    assert half_width < 15.0

    def covered(column: int) -> bool:
        """Say whether a column has a stretch left out.

        Parameters
        ----------
        column : `int`
            The column of the image.

        Returns
        -------
        is_covered : `bool`
            `True` when some of the column is left out.
        """
        return neighbors.blocked_intervals(True, column, TARGET_ROW_PX, BOX_HALF_WIDTH_PX).shape[0] > 0

    # Positive first order: from 20 to 120 px after the zero order.
    assert not covered(219)
    assert covered(220)
    assert covered(320)
    assert not covered(321)
    # Negative first order: from 120 to 20 px before the zero order.
    assert not covered(79)
    assert covered(80)
    assert covered(180)
    # The zero order covers the columns within the half-width of it.
    assert covered(200)
    assert covered(200 - int(half_width))
    assert not covered(200 - int(half_width) - 1)


def test_a_tilted_dispersion_and_both_orientations_give_the_same_strips() -> None:
    """Verify the strip follows a tilted trail, in rows and in columns."""
    angle = math.radians(10.0)
    vector = (math.cos(angle), math.sin(angle))
    zero_order = (100.0, 40.0)
    snr = _trail_signal_to_noise_for(60.0)
    horizontal = _neighbors([(zero_order, snr)], vector=vector)
    vertical = _neighbors([((zero_order[1], zero_order[0]), snr)], vector=(vector[1], vector[0]))
    assert horizontal is not None and vertical is not None

    column = 300
    intervals = horizontal.blocked_intervals(True, column, 0, 1)
    distance = (column - zero_order[0]) / vector[0]
    expected_center = zero_order[1] + distance * vector[1]
    assert intervals.shape == (1, 2)
    assert np.mean(intervals) == pytest.approx(expected_center)
    # The same trail drawn with x and y swapped: the same strip in rows.
    assert vertical.blocked_intervals(False, column, 0, 1) == pytest.approx(intervals)
    # A vertical trail's zero order covers rows, not columns.
    zero_order_rows = vertical.blocked_intervals(False, int(zero_order[0]), 0, 1)
    assert zero_order_rows.shape[0] >= 1


def test_a_brighter_neighbor_gets_a_wider_strip() -> None:
    """Verify the strip grows with brightness and has a floor."""
    widths = [
        wing_half_width_px(peak_over_noise(snr, TRAIL_WIDTH_PX, BOX_HALF_WIDTH_PX, BOX_COUNT), TRAIL_WIDTH_PX)
        for snr in (300.0, 1000.0, 3000.0, 8000.0)
    ]
    assert widths == sorted(widths)
    assert widths[-1] > 2.0 * widths[0]
    near = _neighbors([((30.0, TARGET_ROW_PX + 20.0), 400.0)])
    bright = _neighbors([((30.0, TARGET_ROW_PX + 20.0), 4000.0)])
    assert near is not None and bright is not None
    near_strip = near.blocked_intervals(True, 200, TARGET_ROW_PX, BOX_HALF_WIDTH_PX)[0]
    bright_strip = bright.blocked_intervals(True, 200, TARGET_ROW_PX, BOX_HALF_WIDTH_PX)[0]
    assert bright_strip[1] - bright_strip[0] > near_strip[1] - near_strip[0]
    # A faint neighbor gets the floor: box half-width plus the margin.
    floor = BOX_HALF_WIDTH_PX + float(resolve(SKY_NEIGHBOR_MASK_MARGIN_PX).value)
    assert near_strip[1] - near_strip[0] >= 2.0 * floor - 1e-9
    assert wing_half_width_px(0.5, TRAIL_WIDTH_PX) == pytest.approx(0.0)


def test_a_neighbor_with_no_estimate_is_not_kept_out() -> None:
    """Verify a placement with no trail signal-to-noise is left alone."""
    assert _neighbors([((30.0, 70.0), None), ((30.0, 80.0), float("nan"))]) is None
    assert (
        sky_neighbor_mask.build_neighbor_trails([], HORIZONTAL_VECTOR, 20.0, 300.0, (0.0, 0.0), 4.0, 40.0)
        is None
    )


@pytest.mark.spawns_processes
def test_a_pool_gives_the_same_spectra_and_mask_counts_as_one_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the neighbors reach the workers: pooled and single runs agree."""
    monkeypatch.setattr(sky_neighbor_mask, "NEIGHBOR_SKY_MASK_IS_ON", True)
    pipeline = _build_pipeline()
    positions = [(100.0, 60.0), (109.0, 60.0), (350.0, 70.0), (470.0, 90.0)]
    image = _ArrayImage(_image_with_trails(pipeline, positions))
    runs = []
    for worker_count in (1, 2):
        placements = _placements(positions)
        placements[1].trail_signal_to_noise = 3000.0
        monkeypatch.setattr(
            pipeline, "_extraction_worker_count", lambda _stars, _angle, count=worker_count: count
        )
        runs.append(
            pipeline.process_image(
                image,
                target_stars=placements,
                auto_detect_angle=False,
                placed_star_positions=[(id(star), star.position) for star in placements],
                placed_star_trail_signal_to_noise={
                    id(star): star.trail_signal_to_noise
                    for star in placements
                    if star.trail_signal_to_noise is not None
                },
            )
        )

    serial, pooled = runs
    assert len(serial) == len(pooled) > 0
    assert any(result["sky_mask_counts"].get("masked_reads") for result in serial)
    for serial_result, pooled_result in zip(serial, pooled, strict=True):
        assert serial_result["extraction_diagnostics"] == pooled_result["extraction_diagnostics"]
        assert serial_result["sky_mask_counts"] == pooled_result["sky_mask_counts"]
        assert "sky_mask_counts" not in serial_result["extraction_diagnostics"]
        np.testing.assert_equal(serial_result["intensities"], pooled_result["intensities"])


def test_the_mask_is_off_by_default_and_then_gives_the_sky_of_no_mask(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the switch is off, builds nothing, and gives the no-mask sky."""
    assert sky_neighbor_mask.NEIGHBOR_SKY_MASK_IS_ON is False
    pipeline = _build_pipeline()
    positions = [(100.0, 60.0), (109.0, 60.0), (350.0, 70.0)]
    image = _ArrayImage(_image_with_trails(pipeline, positions))
    built: list[int] = []
    real_build = sky_neighbor_mask.build_neighbor_trails
    monkeypatch.setattr(
        "astrometricslib.pipelines.spectroscopy.pipeline.build_neighbor_trails",
        lambda *args, **kwargs: built.append(1) or real_build(*args, **kwargs),
    )
    results = []
    for is_on in (False, True):
        monkeypatch.setattr(sky_neighbor_mask, "NEIGHBOR_SKY_MASK_IS_ON", is_on)
        placements = _placements(positions)
        placements[1].trail_signal_to_noise = 3000.0
        results.append(
            pipeline.process_image(
                image,
                target_stars=placements,
                auto_detect_angle=False,
                placed_star_positions=[(id(star), star.position) for star in placements],
                placed_star_trail_signal_to_noise={
                    id(star): star.trail_signal_to_noise
                    for star in placements
                    if star.trail_signal_to_noise is not None
                },
            )
        )
        if not is_on:
            assert built == []
    off, on = results
    assert all(result["sky_mask_counts"] == {} for result in off)
    assert any(result["sky_mask_counts"] for result in on)


@pytest.mark.parametrize(
    ("is_horizontal", "vector"),
    [
        (True, (1.0, 0.0)),
        (True, (0.9701425, 0.2425356)),
        (False, (0.0, 1.0)),
        (False, (-0.2425356, 0.9701425)),
    ],
)
def test_the_raster_covers_the_pixels_of_the_one_line_form(
    is_horizontal: bool, vector: tuple[float, float]
) -> None:
    """Verify band flags from the raster equal the intervals, line by line."""
    generator = np.random.default_rng(7)
    shape = (130, 260)
    positions = [
        ((float(generator.uniform(0, shape[1])), float(generator.uniform(0, shape[0]))), 100.0 * (index + 8))
        for index in range(12)
    ]
    neighbors = build_neighbor_trails(
        positions, vector, 20.0, 90.0, (0.3, -0.2), float(BOX_HALF_WIDTH_PX), BOX_COUNT, TRAIL_WIDTH_PX
    )
    assert neighbors is not None
    line_count = shape[1] if is_horizontal else shape[0]
    across_count = shape[0] if is_horizontal else shape[1]
    for half_width in (2, 4, 7):
        for line in range(line_count):
            for center in generator.integers(0, across_count, size=3):
                intervals = neighbors.blocked_intervals(is_horizontal, line, int(center), half_width)
                if neighbors.has_own_trail_on_line(is_horizontal, line, int(center), half_width, None):
                    continue
                ranges = sky_band_ranges(across_count, float(center), half_width)
                flags = neighbors.band_flags(is_horizontal, shape, line, half_width, ranges)
                for (start, end), band_flags in zip(ranges, flags, strict=True):
                    indices = np.arange(start, end)
                    expected = np.zeros(indices.size, dtype=bool)
                    for lowest, highest in intervals:
                        expected |= (indices >= lowest) & (indices <= highest)
                    assert np.array_equal(band_flags, expected)


def test_a_worker_copy_of_the_mask_carries_no_raster() -> None:
    """Verify a copied mask is small and makes its own raster when asked."""
    neighbors = _neighbors([((200.0, 70.0), 2000.0)])
    assert neighbors is not None
    neighbors.band_flags(True, (IMAGE_HEIGHT_PX, IMAGE_WIDTH_PX), 100, 4, ((0, 10), (20, 30)))
    worker_copy = copy.deepcopy(neighbors)
    assert not worker_copy._rasters
    assert neighbors._rasters
    assert np.array_equal(
        worker_copy._raster(True, (IMAGE_HEIGHT_PX, IMAGE_WIDTH_PX), 4),
        neighbors._raster(True, (IMAGE_HEIGHT_PX, IMAGE_WIDTH_PX), 4),
    )
