"""Purpose: Check that zero orders are placed from a direct image's catalog.

Description: A spectral image is not searched for stars by shape. The
bright dots measure the offset of the direct image's sky map, and each
catalog star is then placed through the map and centered on its zero order.
These tests build their own spectral frames: zero orders with known
positions, each with a trail, over a flat sky with noise. Each test
checks one rule of the placement: a known shift and a small rotation are
found, a catalog star with no zero order is not extracted, a saturated
flat-topped zero order is kept, a placed or seed star whose trail is too
faint for a usable spectrum is not passed on, a frame with no sky map falls
back to its central star, an unnamed dot on a trail is dropped, and the
calibration tuner takes the brightest zero order.
"""

import math
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.wcs import WCS

from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_placement import (
    ReferenceStar,
    SpectralPlacement,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_star_registration import (
    estimate_registration_offset,
    shift_wcs_to_frame,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import (
    PLACEMENT_MINIMUM_SIGNAL_TO_NOISE,
    PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE,
    DispersionGeometry,
    _drop_seeds_on_streaks,
    build_zero_order_placements,
    estimate_trail_signal_to_noise,
    find_zero_order_seeds,
    place_zero_orders,
    solution_rotated_onto_spectral_image,
)
from astrometricslib.pipelines.spectroscopy.utilities.calibration_tuner import SpectroscopyCalibrationTuner
from astrometricslib.test.synthetic.spectral_frame import SATURATION_ADU, make_spectral_frame
from astrometricslib.utilities import CameraConfig, SpectroscopyConfig

SHAPE = (400, 1100)
SKY_ADU = 150.0
NOISE_ADU = 5.0
# Zero orders on the direct image, (x, y). They are far enough from the edge
# and from each other's streaks that none sits on another's streak.
DIRECT_POSITIONS = [
    (120.0, 90.0),
    (160.0, 200.0),
    (130.0, 310.0),
    (300.0, 140.0),
    (260.0, 280.0),
    (520.0, 75.0),
    (560.0, 250.0),
    (700.0, 330.0),
    (800.0, 150.0),
]
FLUXES = [4.0e5, 9.0e5, 2.5e5, 6.0e5, 3.0e5, 5.0e5, 7.0e5, 2.0e5, 3.5e5]
MAGNITUDES = [3.0, 2.0, 4.0, 2.5, 3.5, 3.2, 2.8, 4.2, 3.8]


def _configuration() -> SpectroscopyConfig:
    """Build a horizontal-streak configuration for the synthetic frames.

    Returns
    -------
    configuration : `SpectroscopyConfig`
        A camera and grating whose streak starts 100 px from the zero order.
    """
    camera = CameraConfig(
        name="TestCam",
        pixel_size_um=3.76,
        sensor_width_px=SHAPE[1],
        sensor_height_px=SHAPE[0],
        sensor_min_wavelength=350.0,
        sensor_max_wavelength=900.0,
    )
    return SpectroscopyConfig(
        camera=camera,
        grating_lines_per_mm=100.0,
        grating_distance_mm=16.5,
        dispersion_orientation="horizontal",
        dispersion_direction="positive",
        dispersion_start_px=100.0,
        dispersion_angle_degrees=0.0,
    )


def _frame(
    positions: list[tuple[float, float]],
    fluxes: list[float],
    seed: int = 1,
    continuum_adu: float | list[float] = 250.0,
) -> SimpleNamespace:
    """Draw a spectral frame with a zero order and a streak for each star.

    Parameters
    ----------
    positions : `list` [`tuple` [`float`, `float`]]
        The zero-order ``(x, y)`` of each star.
    fluxes : `list` [`float`]
        The zero-order flux of each star, in ADU.
    seed : `int`, optional
        The seed of the noise.
    continuum_adu : `float` or `list` [`float`], optional
        The light of each streak in one column, in ADU: one value for all
        stars, or one for each.

    Returns
    -------
    image : `types.SimpleNamespace`
        An object with the pixels as ``data``, which is all placement reads.
    """
    total = np.zeros(SHAPE)
    continuums = continuum_adu if isinstance(continuum_adu, list) else [continuum_adu] * len(positions)
    for position, flux, continuum in zip(positions, fluxes, continuums, strict=True):
        single = make_spectral_frame(
            zero_order_xy=position,
            angle_deg=0.0,
            trail_length_px=343,
            continuum_adu=continuum,
            lines=(),
            zero_order_flux_adu=flux,
            sky_adu=0.0,
            seed=seed,
            shape=SHAPE,
            add_noise=False,
        )
        # The streak of a real star starts 100 px from its zero order (the
        # configured start). The synthetic generator starts it at the zero
        # order, so the columns in between are cleared.
        first_column = int(position[0]) + 12
        single.image[:, first_column : int(position[0]) + 100] = 0.0
        total += single.image
    noise = np.random.default_rng(seed).normal(0.0, NOISE_ADU, SHAPE)
    return SimpleNamespace(data=np.clip(total + SKY_ADU + noise, 0.0, SATURATION_ADU))


def _direct_wcs() -> WCS:
    """Build the sky map of the direct image.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        A tangent-plane map with 1.5 arcsecond pixels, in the direct
        image's pixels.
    """
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crpix = [550.0, 200.0]
    wcs.wcs.crval = [150.0, 20.0]
    wcs.wcs.cdelt = [-1.5 / 3600.0, 1.5 / 3600.0]
    return wcs


def _catalog(wcs: WCS, positions: list[tuple[float, float]], magnitudes: list[float]) -> list[ReferenceStar]:
    """Make catalog stars at known pixels of a sky map.

    Parameters
    ----------
    wcs : `astropy.wcs.WCS`
        The map of the direct image.
    positions : `list` [`tuple` [`float`, `float`]]
        Where each star is in the direct image's pixels.
    magnitudes : `list` [`float`]
        The magnitude of each star.

    Returns
    -------
    stars : `list` [`ReferenceStar`]
        Named stars with sky positions.
    """
    stars = []
    for index, ((x, y), magnitude) in enumerate(zip(positions, magnitudes, strict=True)):
        right_ascension, declination = wcs.all_pix2world(x, y, 0)
        star_id = f"HD {1000 + index}"
        stars.append(
            ReferenceStar(
                star_id=star_id,
                name=star_id,
                right_ascension=float(right_ascension),
                declination=float(declination),
                magnitude=magnitude,
            )
        )
    return stars


def _xy(star: SpectralPlacement) -> tuple[float, float]:
    """Read a star's centered position.

    Parameters
    ----------
    star : `SpectralPlacement`
        A placed dot.

    Returns
    -------
    position : `tuple` [`float`, `float`]
        The ``(x, y)`` of the star.
    """
    return star.x, star.y


def test_a_known_shift_is_found_and_every_catalog_star_is_placed() -> None:
    """Verify that placement follows the measured shift."""
    shift = (3.4, -2.1)
    truth = [(x + shift[0], y + shift[1]) for x, y in DIRECT_POSITIONS]
    image = _frame(truth, FLUXES)
    wcs = _direct_wcs()
    catalog = _catalog(wcs, DIRECT_POSITIONS, MAGNITUDES)
    configuration = _configuration()

    seeds = find_zero_order_seeds(image, configuration)
    offset = estimate_registration_offset(seeds, catalog, wcs, 50.0)
    assert offset == pytest.approx(shift, abs=0.3)
    stars = place_zero_orders(image, configuration, seeds, catalog, shift_wcs_to_frame(wcs, offset))

    assert sorted(star.star_id for star in stars) == sorted(star.star_id for star in catalog)
    assert {star.position_source for star in stars} == {"placed"}
    for star, expected in zip(sorted(stars, key=lambda found: found.star_id), truth, strict=True):
        assert _xy(star) == pytest.approx(expected, abs=0.2)
    assert [star.flux for star in stars] == sorted((star.flux for star in stars), reverse=True)


def test_a_small_rotation_is_found_from_the_seeds() -> None:
    """Verify that stars are placed when the image is turned a little."""
    angle = np.radians(3.0)
    center = np.array([300.0, 200.0])
    rotation = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    truth = [tuple(center + rotation @ (np.array(p) - center) + [2.0, 1.0]) for p in DIRECT_POSITIONS]
    image = _frame(truth, FLUXES)
    wcs = _direct_wcs()
    catalog = _catalog(wcs, DIRECT_POSITIONS, MAGNITUDES)
    configuration = _configuration()

    seeds = find_zero_order_seeds(image, configuration)
    sky_map = solution_rotated_onto_spectral_image(seeds, catalog, wcs)
    assert sky_map is not None
    stars = place_zero_orders(image, configuration, seeds, catalog, sky_map)

    assert len(stars) == len(catalog)
    for star, expected in zip(sorted(stars, key=lambda found: found.star_id), truth, strict=True):
        assert _xy(star) == pytest.approx(expected, abs=0.5)


def test_a_catalog_star_with_no_zero_order_is_not_extracted() -> None:
    """Verify that an empty place, an off-frame star and a faint one go."""
    image = _frame(
        [*DIRECT_POSITIONS, (700.0, 100.0)], [*FLUXES, 60.0], continuum_adu=[*[250.0] * len(FLUXES), 0.0]
    )
    wcs = _direct_wcs()
    on_frame = _catalog(wcs, DIRECT_POSITIONS, MAGNITUDES)
    empty = _catalog(wcs, [(520.0, 330.0)], [5.0])[0]
    off_frame = _catalog(wcs, [(2500.0, 330.0)], [5.0])[0]
    faint = _catalog(wcs, [(700.0, 100.0)], [9.0])[0]
    for index, star in enumerate((empty, off_frame, faint)):
        star.star_id = star.name = f"HD {2000 + index}"
    configuration = _configuration()

    seeds = find_zero_order_seeds(image, configuration)
    stars = place_zero_orders(image, configuration, seeds, [*on_frame, empty, off_frame, faint], wcs)

    assert {star.star_id for star in stars} == {star.star_id for star in on_frame}


def test_a_placed_star_with_a_faint_trail_is_not_extracted_but_a_strong_one_is() -> None:
    """Verify the trail check drops a placed star with no usable trail only."""
    faint_position = (700.0, 100.0)
    image = _frame(
        [*DIRECT_POSITIONS, faint_position], [*FLUXES, 3000.0], continuum_adu=[*[250.0] * len(FLUXES), 0.0]
    )
    wcs = _direct_wcs()
    catalog = _catalog(wcs, [*DIRECT_POSITIONS, faint_position], [*MAGNITUDES, 8.0])
    faint = catalog[-1]
    configuration = _configuration()
    limit = float(PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE.default)

    seeds = find_zero_order_seeds(image, configuration)
    faint_seed = min(seeds, key=lambda seed: np.hypot(*np.subtract(_xy(seed), faint_position)))
    stars = place_zero_orders(image, configuration, seeds, catalog, wcs)

    # The faint star's zero order is a real dot (above the finding limit),
    # so it is a seed, but it has no trail to read a spectrum from.
    assert faint_seed.signal_to_noise > float(PLACEMENT_MINIMUM_SIGNAL_TO_NOISE.default)
    assert faint.star_id not in {star.star_id for star in stars}
    assert {star.star_id for star in stars} == {star.star_id for star in catalog} - {faint.star_id}
    assert all(star.trail_signal_to_noise >= limit for star in stars)


def test_a_faint_seed_is_not_extracted_when_there_is_no_sky_map(caplog: pytest.LogCaptureFixture) -> None:
    """Check a trail-less dot goes, a strong one stays, and it is named."""
    image = _frame([DIRECT_POSITIONS[1], (700.0, 100.0)], [FLUXES[1], 3000.0], continuum_adu=[250.0, 0.0])
    configuration = _configuration()

    seeds = find_zero_order_seeds(image, configuration)
    with caplog.at_level("INFO"):
        stars = place_zero_orders(image, configuration, seeds)
    lines = [record.getMessage() for record in caplog.records if record.getMessage().startswith("Kept ")]
    assert len(lines) == 1
    assert lines[0].startswith("Kept 1 of 2 stars: 1 have a trail estimate below a signal-to-noise of ")
    assert "(700." in lines[0] and "Star_" not in lines[0]

    assert len(seeds) == 2
    assert [star.position_source for star in stars] == ["seed"]
    assert _xy(stars[0]) == pytest.approx(DIRECT_POSITIONS[1], abs=0.5)


def test_the_trail_estimate_grows_with_the_trail_light_and_is_none_off_the_frame() -> None:
    """Verify the estimate reads the trail: strong, absent, off the frame."""
    image = _frame(
        [DIRECT_POSITIONS[1], DIRECT_POSITIONS[6]], [FLUXES[1], FLUXES[6]], continuum_adu=[250.0, 0.0]
    )
    geometry = DispersionGeometry.from_configuration(_configuration())

    strong = estimate_trail_signal_to_noise(image.data, DIRECT_POSITIONS[1], geometry)
    absent = estimate_trail_signal_to_noise(image.data, DIRECT_POSITIONS[6], geometry)

    assert strong is not None and strong > 2.0 * float(PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE.default)
    assert absent is not None and abs(absent) < float(PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE.default)
    assert estimate_trail_signal_to_noise(image.data, (SHAPE[1] - 5.0, 200.0), geometry) is None


def test_a_faint_star_with_a_bright_neighbor_trail_in_one_sky_band_keeps_a_positive_estimate() -> None:
    """Verify one contaminated sky band does not sink a real star's estimate.

    A bright neighbor's trail fills the band on one side with noisy light. Its
    scatter raises the reference noise of the two-band sky test, the test
    misses, and the mean of both bands was taken as the sky, which was too high
    (Albireo B, HD 183914, read -59 and was dropped). The screen takes the
    lower band median instead.
    """
    position = DIRECT_POSITIONS[1]
    image = _frame([position], [FLUXES[1]], continuum_adu=[250.0])
    geometry = DispersionGeometry.from_configuration(_configuration())
    clean = estimate_trail_signal_to_noise(image.data, position, geometry)

    near_edge = int(position[1]) + math.ceil(geometry.extraction_radius) + 6 - 2
    rows = slice(near_edge, near_edge + 14)
    columns = slice(int(position[0]) + 10, int(position[0]) + 380)
    generator = np.random.default_rng(3)
    image.data[rows, columns] += generator.normal(2500.0, 2500.0, image.data[rows, columns].shape)
    contaminated = estimate_trail_signal_to_noise(image.data, position, geometry)

    assert clean is not None and contaminated is not None
    assert contaminated > float(PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE.default)


def test_the_trail_estimate_follows_the_tilt_the_configuration_gives() -> None:
    """Verify a tilted trail reads strong only when the tilt is configured.

    This was the cause of a lost target star: the placement read the trail
    along an untilted line, so the bright trail of gam Cas fell into the sky
    bands beside the reading boxes and the estimate came out hugely negative.
    """
    position = DIRECT_POSITIONS[1]
    tilt_degrees = 6.0
    truth = make_spectral_frame(
        zero_order_xy=position,
        angle_deg=tilt_degrees,
        trail_length_px=343,
        continuum_adu=2500.0,
        lines=(),
        zero_order_flux_adu=FLUXES[1],
        sky_adu=SKY_ADU,
        shape=SHAPE,
    )
    truth.image[:, int(position[0]) + 12 : int(position[0]) + 100] = SKY_ADU
    plane = np.clip(truth.image, 0.0, SATURATION_ADU)
    tilted_configuration = _configuration()
    tilted_configuration.dispersion_angle_degrees = -tilt_degrees
    limit = float(PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE.default)

    followed = estimate_trail_signal_to_noise(
        plane, position, DispersionGeometry.from_configuration(tilted_configuration)
    )
    missed = estimate_trail_signal_to_noise(
        plane, position, DispersionGeometry.from_configuration(_configuration())
    )

    assert followed is not None and followed > 2.0 * limit
    assert missed is None or missed < 0.5 * followed


def test_the_target_star_is_kept_even_when_its_trail_estimate_is_below_the_limit() -> None:
    """Verify the trail check never removes the stack's own target star."""
    faint_position = (700.0, 100.0)
    image = _frame(
        [*DIRECT_POSITIONS, faint_position], [*FLUXES, 3000.0], continuum_adu=[*[250.0] * len(FLUXES), 0.0]
    )
    wcs = _direct_wcs()
    catalog = _catalog(wcs, [*DIRECT_POSITIONS, faint_position], [*MAGNITUDES, 8.0])
    faint = catalog[-1]
    configuration = _configuration()
    seeds = find_zero_order_seeds(image, configuration)

    without_target = place_zero_orders(image, configuration, seeds, catalog, wcs)
    with_target = place_zero_orders(
        image, configuration, seeds, catalog, wcs, target_star_ids=[faint.star_id]
    )

    assert faint.star_id not in {star.star_id for star in without_target}
    assert faint.star_id in {star.star_id for star in with_target}


def test_a_saturated_flat_topped_zero_order_is_placed_and_kept() -> None:
    """Verify that a zero order clipped at the sensor limit is still a star."""
    image = _frame([DIRECT_POSITIONS[0]], [8.0e6])
    assert (image.data >= SATURATION_ADU).sum() > 20
    wcs = _direct_wcs()
    catalog = _catalog(wcs, [DIRECT_POSITIONS[0]], [1.0])
    configuration = _configuration()

    seeds = find_zero_order_seeds(image, configuration)
    stars = place_zero_orders(image, configuration, seeds, catalog, wcs)

    assert [star.star_id for star in stars] == [catalog[0].star_id]
    assert _xy(stars[0]) == pytest.approx(DIRECT_POSITIONS[0], abs=0.3)
    assert stars[0].peak > 0.9 * (SATURATION_ADU - SKY_ADU)
    assert stars[0].signal_to_noise > 100.0


def test_a_saturated_target_beside_a_brighter_neighbor_is_placed_under_its_own_name() -> None:
    """Verify that two close zero orders, one clipped, are each placed once."""
    target_position, neighbor_position = (300.0, 150.0), (350.0, 175.0)
    image = _frame([target_position, neighbor_position], [8.0e6, 3.0e7])
    wcs = _direct_wcs()
    target, neighbor = _catalog(wcs, [target_position, neighbor_position], [2.0, 1.0])
    configuration = _configuration()

    seeds = find_zero_order_seeds(image, configuration)
    sky_map = solution_rotated_onto_spectral_image(seeds, [target, neighbor], wcs) or wcs
    stars = {
        star.star_id: star
        for star in place_zero_orders(image, configuration, seeds, [target, neighbor], sky_map)
    }

    assert set(stars) == {target.star_id, neighbor.star_id}
    assert _xy(stars[target.star_id]) == pytest.approx(target_position, abs=0.5)
    assert _xy(stars[neighbor.star_id]) == pytest.approx(neighbor_position, abs=0.5)


def test_with_no_sky_map_the_central_star_is_found() -> None:
    """Verify the fallback: with no seeds and no map, the center is kept."""
    center = (SHAPE[1] / 2.0, SHAPE[0] / 2.0)
    image = _frame([center], [1.0e6])
    configuration = _configuration()

    stars = place_zero_orders(image, configuration, [])

    assert len(stars) == 1
    assert stars[0].position_source == "central"
    assert _xy(stars[0]) == pytest.approx(center, abs=0.5)
    # A seed at the same place is not added twice.
    seeds = find_zero_order_seeds(image, configuration)
    assert len(place_zero_orders(image, configuration, seeds)) == 1


def test_an_unnamed_dot_on_a_trail_is_dropped_but_a_named_one_is_kept() -> None:
    """Verify the trail rule for dots that no catalog star explains."""
    image = _frame([(120.0, 200.0)], [2.0e6])
    rows, columns = np.mgrid[0 : SHAPE[0], 0 : SHAPE[1]]
    # A bright dot 180 px along the star's streak, with no streak of its own.
    image.data += 3.0e4 * np.exp(-((columns - 300.0) ** 2 + (rows - 201.0) ** 2) / (2 * 1.6**2))
    configuration = _configuration()
    seeds = find_zero_order_seeds(image, configuration)

    assert len(seeds) == 1
    assert _xy(seeds[0]) == pytest.approx((120.0, 200.0), abs=0.3)
    # A dot that a catalog name explains is a real companion, and is kept.
    companion = SpectralPlacement(star_id="HD 99", x=300.0, y=201.0, position_source="seed", flux=1.0e5)
    kept = place_zero_orders(image, configuration, [*seeds, companion])
    assert [star.star_id for star in kept] == ["Star_1", "HD 99"]


def test_an_unnamed_dot_on_a_bright_stars_negative_order_is_dropped_but_a_named_one_is_kept() -> None:
    """Verify the mirror-streak rule 900 px before a bright star."""
    geometry = SimpleNamespace(
        dispersion_vector=np.array([1.0, 0.0]),
        zero_order_offset_px=335.0,
        expected_length_px=630.0,
        extraction_radius=20.0,
    )
    bright = SpectralPlacement(star_id="HD 1", x=2000.0, y=500.0, position_source="seed", flux=1.0e6)
    blob = SpectralPlacement(star_id="Star_1", x=1100.0, y=501.0, position_source="seed", flux=1.0e3)
    named = SpectralPlacement(star_id="HD 2", x=1100.0, y=501.0, position_source="seed", flux=1.0e3)
    off_line = SpectralPlacement(star_id="Star_2", x=1100.0, y=600.0, position_source="seed", flux=1.0e3)

    kept = _drop_seeds_on_streaks([bright, blob, off_line], geometry)  # type: ignore[arg-type]
    assert [star.star_id for star in kept] == ["HD 1", "Star_2"]
    kept = _drop_seeds_on_streaks([bright, named], geometry)  # type: ignore[arg-type]
    assert [star.star_id for star in kept] == ["HD 1", "HD 2"]


def test_the_mirror_test_is_skipped_before_seeds_are_matched_to_the_catalog() -> None:
    """Verify an unmatched seed on a mirror streak survives the seed search.

    At that stage a real catalog star on a mirror still looks unnamed, so
    only `place_zero_orders` (after matching) may drop it. A seed on the
    forward streak is still dropped.
    """
    geometry = SimpleNamespace(
        dispersion_vector=np.array([1.0, 0.0]),
        zero_order_offset_px=335.0,
        expected_length_px=630.0,
        extraction_radius=20.0,
    )
    bright = SpectralPlacement(star_id="HD 1", x=2000.0, y=500.0, position_source="seed", flux=1.0e6)
    on_mirror = SpectralPlacement(star_id="Star_1", x=1100.0, y=501.0, position_source="seed", flux=1.0e3)
    on_streak = SpectralPlacement(star_id="Star_2", x=2500.0, y=501.0, position_source="seed", flux=1.0e3)

    kept = _drop_seeds_on_streaks([bright, on_mirror, on_streak], geometry, drop_on_mirror=False)  # type: ignore[arg-type]

    assert [star.star_id for star in kept] == ["HD 1", "Star_1"]


def _second_order_case() -> tuple[SimpleNamespace, SpectralPlacement]:
    """Build the streak geometry and a bright owner star for these tests.

    Returns
    -------
    geometry : `types.SimpleNamespace`
        A horizontal streak with a 335 px start and a 630 px length.
    bright : `SpectralPlacement`
        The bright star that owns the trails.
    """
    geometry = SimpleNamespace(
        dispersion_vector=np.array([1.0, 0.0]),
        zero_order_offset_px=335.0,
        expected_length_px=630.0,
        extraction_radius=20.0,
    )
    bright = SpectralPlacement(star_id="HD 1", x=3000.0, y=500.0, position_source="seed", flux=1.0e6)
    return geometry, bright


@pytest.mark.parametrize("offset_px", [-1100.0, 1300.0])
def test_an_unnamed_dot_on_a_second_order_is_dropped_only_after_matching(offset_px: float) -> None:
    """Verify a second order drops an unnamed dot, but only after matching."""
    geometry, bright = _second_order_case()
    blob = SpectralPlacement(
        star_id="Star_1", x=bright.x + offset_px, y=501.0, position_source="seed", flux=1.0e3
    )

    kept = _drop_seeds_on_streaks([bright, blob], geometry, drop_on_mirror=True)  # type: ignore[arg-type]
    assert [star.star_id for star in kept] == ["HD 1"]
    kept = _drop_seeds_on_streaks([bright, blob], geometry, drop_on_mirror=False)  # type: ignore[arg-type]
    assert [star.star_id for star in kept] == ["HD 1", "Star_1"]


@pytest.mark.parametrize("offset_px", [-1100.0, 1300.0])
def test_a_named_star_on_a_second_order_is_kept(offset_px: float) -> None:
    """Verify a catalog star on a second order is kept."""
    geometry, bright = _second_order_case()
    named = SpectralPlacement(
        star_id="HD 2", x=bright.x + offset_px, y=501.0, position_source="seed", flux=1.0e3
    )

    kept = _drop_seeds_on_streaks([bright, named], geometry, drop_on_mirror=True)  # type: ignore[arg-type]

    assert [star.star_id for star in kept] == ["HD 1", "HD 2"]


@pytest.mark.parametrize("offset_px", [-1980.0, 1980.0])
def test_an_unnamed_dot_past_the_end_of_a_second_order_is_kept(offset_px: float) -> None:
    """Verify a seed 50 px past the second order's end (1930 px) is kept."""
    geometry, bright = _second_order_case()
    far = SpectralPlacement(
        star_id="Star_1", x=bright.x + offset_px, y=501.0, position_source="seed", flux=1.0e3
    )

    kept = _drop_seeds_on_streaks([bright, far], geometry, drop_on_mirror=True)  # type: ignore[arg-type]

    assert [star.star_id for star in kept] == ["HD 1", "Star_1"]


def test_the_dispersion_geometry_reads_the_configuration() -> None:
    """Verify the streak direction and start that placement uses."""
    geometry = DispersionGeometry.from_configuration(_configuration())

    assert geometry.orientation == "horizontal"
    assert geometry.dispersion_vector == pytest.approx([1.0, 0.0])
    assert geometry.zero_order_offset_px == pytest.approx(100.0)


def test_a_dot_below_the_signal_to_noise_limit_is_not_a_seed() -> None:
    """Verify the signal-to-noise limit decides which dots count."""
    image = _frame([DIRECT_POSITIONS[0]], [80.0], continuum_adu=0.0)

    assert find_zero_order_seeds(image, _configuration()) == []
    assert PLACEMENT_MINIMUM_SIGNAL_TO_NOISE.default == pytest.approx(5.0)


def test_the_calibration_tuner_takes_the_brightest_placed_zero_order() -> None:
    """Verify the tuner's star is the zero order with the most light."""
    image = _frame(DIRECT_POSITIONS, FLUXES)
    brightest = DIRECT_POSITIONS[int(np.argmax(FLUXES))]

    tuner = SpectroscopyCalibrationTuner.__new__(SpectroscopyCalibrationTuner)
    position = tuner._resolve_calibration_star_position(image, _configuration(), None)

    assert position == pytest.approx(brightest, abs=0.3)
    assert tuner._resolve_calibration_star_position(image, _configuration(), (5.0, 6.0)) == (5.0, 6.0)


def test_the_placements_for_a_single_frame_list_its_stars_brightest_first() -> None:
    """Verify the dots the single-frame callers and the scripts use."""
    image = _frame(DIRECT_POSITIONS, FLUXES)

    placements = build_zero_order_placements(image, _configuration())

    assert len(placements) == len(DIRECT_POSITIONS)
    fluxes = [star.flux for star in placements]
    assert fluxes == sorted(fluxes, reverse=True)


def test_a_faint_star_beside_a_bright_trail_passes_the_screen_with_the_capped_radius() -> None:
    """Verify a close neighbor's trail does not sink the faint star's estimate.

    A bright star's trail 17 px from a faint star's (as on Albireo) falls
    into the faint star's sky band when the full box is read. The screen
    shrinks the box the way full extraction does, so the faint star passes on
    its own light and not on the neighbor's.
    """
    bright, faint = (160.0, 200.0), (160.0, 217.0)
    image = _frame([bright, faint], [FLUXES[1], FLUXES[1]], continuum_adu=[1700.0, 250.0])
    geometry = DispersionGeometry.from_configuration(_configuration())
    limit = float(PLACEMENT_MINIMUM_TRAIL_SIGNAL_TO_NOISE.default)

    full_box = estimate_trail_signal_to_noise(image.data, faint, geometry)
    capped = estimate_trail_signal_to_noise(image.data, faint, geometry, [bright])

    # The full box also takes in the bright neighbor's light, so it reads
    # higher than the star's own trail does. The capped box does not.
    assert full_box is not None and capped is not None
    assert capped >= limit
    assert capped < full_box
