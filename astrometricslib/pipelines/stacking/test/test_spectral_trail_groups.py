"""Purpose: Unit tests for choosing exposure groups per star in a stack.

Description: A bright star's trail runs into the top of the camera's linear
range in the long exposure groups, and the per-pixel blend still gives those
groups most of the weight there. These tests build synthetic group stacks with
one bright and one faint trail and check that the bright trail comes only from
groups that stay below the spectral trust limit while the faint trail uses all
of them, that the brighter star's choice wins where two trails overlap, that
the sky outside the trails keeps the ordinary blend, that a group clipped at
zero keeps a believable brightness ratio, and that an imaging stack is
combined as before.
"""

import numpy as np
import pytest

from astrometricslib.pipelines.stacking.processing import group_combination
from astrometricslib.pipelines.stacking.processing.group_combination import (
    _prepare_group_inputs,
    combine_exposure_group_images,
    measure_exposure_group_gains,
)
from astrometricslib.pipelines.stacking.processing.spectral_trail_groups import (
    SPECTRAL_TRUST_LIMIT,
    TrailGeometry,
    TrailGroupChoices,
    choose_trail_groups,
    trail_geometry_for_camera,
    trail_region,
)

ROWS = 160
COLUMNS = 120
# A vertical trail that starts 20 rows below its zero order and is 80 rows
# long, read in a box 2 pixels each side with sky bands out to 6 pixels.
GEOMETRY = TrailGeometry(
    dispersion_vector=np.array([0.0, 1.0]),
    offset_px=20.0,
    length_px=80.0,
    box_half_width_px=2.0,
    region_half_width_px=6.0,
)
BRIGHT_STAR = (30.0, 10.0)
FAINT_STAR = (90.0, 10.0)
SHORT_SECONDS = 1.0
LONG_SECONDS = 4.0
NOISE = 1e-4


def compress(value: np.ndarray) -> np.ndarray:
    """Bend the response over above 0.4 of full scale, as a sensor does.

    Parameters
    ----------
    value : `numpy.ndarray`
        What a linear sensor would read, as a share of full scale.

    Returns
    -------
    reading : `numpy.ndarray`
        The reading, which keeps rising at 0.4 of the linear slope above the
        bend, so the stack shows no saturation plateau.
    """
    return np.where(value < 0.4, value, 0.4 + 0.4 * (value - 0.4))


def make_rates(bright_rate: float = 0.25, faint_rate: float = 0.02) -> np.ndarray:
    """Build the true light per second: sky, smooth glows and two trails.

    The glows give the brightness ratio between groups plenty of pixels to
    be measured on.

    Returns
    -------
    rates : `numpy.ndarray`
        The light per second at every pixel, as a share of full scale.
    """
    rows, columns = np.mgrid[0:ROWS, 0:COLUMNS]
    rates = np.full((ROWS, COLUMNS), 0.001)
    for center_row, center_column in ((60, 60), (110, 60), (40, 100)):
        rates += 0.05 * np.exp(-((rows - center_row) ** 2 + (columns - center_column) ** 2) / (2 * 12.0**2))
    for column, rate in ((30, bright_rate), (90, faint_rate)):
        # A real spectrum is not flat along its length; a flat top would look
        # like a saturation plateau.
        along = np.clip((rows - 30) / 80.0, 0.0, 1.0)
        trail = (
            np.exp(-((columns - column) ** 2) / (2 * 1.0**2))
            * (0.3 + 0.7 * np.sin(np.pi * along))
            * ((rows >= 30) & (rows <= 110))
        )
        rates += rate * trail
    return rates


def make_groups(rates: np.ndarray, seed: int = 1) -> list[np.ndarray]:
    """Make the short and the long group stack of one scene.

    The long group's response bends over at the bright end; the short group's
    does not reach it.

    Returns
    -------
    images : `list` [`numpy.ndarray`]
        The short group, then the long group.
    """
    generator = np.random.default_rng(seed)
    short = rates * SHORT_SECONDS + generator.normal(0.0, NOISE, rates.shape)
    long = compress(rates * LONG_SECONDS) + generator.normal(0.0, NOISE, rates.shape)
    return [short, long]


def test_a_bright_trail_uses_only_the_short_group_and_a_faint_one_uses_both() -> None:
    """A bright trail drops the long group; a faint trail keeps both."""
    images = make_groups(make_rates())
    choices = choose_trail_groups(images, [BRIGHT_STAR, FAINT_STAR], GEOMETRY)
    bright, faint = choices.stars
    assert bright.used == (True, False)
    assert faint.used == (True, True)
    assert bright.peaks[1] > SPECTRAL_TRUST_LIMIT.default > bright.peaks[0]
    assert not bright.all_above_limit
    # The long group is left out along the bright star's whole trail region
    # and nowhere else.
    long_excluded = choices.exclusion_masks[1]
    assert long_excluded[40:100, 30].all()
    assert long_excluded[40:100, 25:36].all()
    assert not long_excluded[:, 60:].any()
    assert not long_excluded[:30, :].any()
    assert not choices.exclusion_masks[0].any()


def test_the_group_with_the_lowest_peak_is_used_when_all_are_above_the_limit() -> None:
    """A star too bright for every group still gets its least bright group."""
    rates = make_rates(bright_rate=2.0)
    images = [compress(rates * 1.0), compress(rates * 4.0)]
    choices = choose_trail_groups(images, [BRIGHT_STAR], GEOMETRY, trust_limit=0.3)
    star = choices.stars[0]
    assert star.all_above_limit
    assert star.used == (True, False)


def test_where_two_trails_overlap_the_brighter_stars_choice_wins() -> None:
    """The brighter star's choice wins where two trails overlap."""
    rates = make_rates()
    images = make_groups(rates)
    # A faint star whose trail region overlaps the bright star's by 4 columns.
    neighbor = (40.0, 10.0)
    bright_first = choose_trail_groups(images, [BRIGHT_STAR, neighbor], GEOMETRY)
    long_excluded = bright_first.exclusion_masks[1]
    # Columns 34 and 35 lie in both regions: the bright star's set wins.
    assert long_excluded[60, 34:36].all()
    # Column 44 is only in the neighbor's region: both groups used.
    assert not long_excluded[60, 44]
    # Listed the other way round, the neighbor would win the overlap.
    neighbor_first = choose_trail_groups(images, [neighbor, BRIGHT_STAR], GEOMETRY)
    assert not neighbor_first.exclusion_masks[1][60, 35]


def test_a_trail_region_is_cut_to_the_image() -> None:
    """A trail is cut to the image; one off the frame has no pixels."""
    window, inside = trail_region((ROWS, COLUMNS), (60.0, 100.0), GEOMETRY, 6.0)
    assert window[0].stop == ROWS
    assert inside.any()
    window, inside = trail_region((ROWS, COLUMNS), (60.0, 150.0), GEOMETRY, 6.0)
    assert not inside.any()


def test_the_combined_trail_comes_from_the_short_group_and_the_sky_keeps_the_blend() -> None:
    """The bright trail reads true and the sky keeps the blend."""
    rates = make_rates()
    images = make_groups(rates)
    exposures = [SHORT_SECONDS, LONG_SECONDS]

    def chooser(_provisional: np.ndarray) -> TrailGroupChoices:
        """Choose the groups of the two known stars.

        Returns
        -------
        choices : `TrailGroupChoices`
            The choices for the bright and the faint star.
        """
        return choose_trail_groups(images, [BRIGHT_STAR, FAINT_STAR], GEOMETRY)

    plain = combine_exposure_group_images(images, exposures, use_star_fluxes=False)
    chosen = combine_exposure_group_images(images, exposures, use_star_fluxes=False, trail_chooser=chooser)
    mean_exposure = float(np.mean(exposures))
    truth = rates * mean_exposure
    bright_trail = (slice(50, 90), 30)
    # The long group's compressed reading drags the plain blend low.
    assert np.mean(plain.image[bright_trail] / truth[bright_trail]) < 0.9
    assert np.mean(chosen.image[bright_trail] / truth[bright_trail]) == pytest.approx(1.0, rel=0.03)
    # The faint trail and the pixels outside every trail are untouched.
    faint_trail = (slice(50, 90), 90)
    np.testing.assert_allclose(chosen.image[faint_trail], plain.image[faint_trail], rtol=1e-5)
    outside = np.ones((ROWS, COLUMNS), dtype=bool)
    outside[20:120, 20:40] = False
    outside[20:120, 80:100] = False
    np.testing.assert_array_equal(chosen.image[outside], plain.image[outside])
    assert chosen.trail_choices is not None
    assert plain.trail_choices is None


def test_a_chooser_that_finds_no_star_leaves_the_blend_as_it_was() -> None:
    """A chooser that returns nothing gives the plain per-pixel blend."""
    images = make_groups(make_rates())
    exposures = [SHORT_SECONDS, LONG_SECONDS]
    plain = combine_exposure_group_images(images, exposures, use_star_fluxes=False)
    nothing = combine_exposure_group_images(
        images, exposures, use_star_fluxes=False, trail_chooser=lambda _provisional: None
    )
    np.testing.assert_array_equal(nothing.image, plain.image)


def test_a_group_clipped_at_zero_keeps_a_believable_ratio_measured_below_the_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A clipped short group is judged below the limit, not on a bent end.

    The long group reads the glows low where they pass the bend of the
    response. Measured over those pixels the short group looks brighter per
    second than the long one; measured below the trust limit it reads its
    true brightness (1.0 per second, both groups seeing one scene).
    """
    rates = make_rates() * 12.0
    generator = np.random.default_rng(3)
    long = compress(rates * LONG_SECONDS) + generator.normal(0.0, NOISE, rates.shape)
    short_exposure = 0.5
    short = np.clip(rates * short_exposure + generator.normal(0.0, NOISE, rates.shape) - 0.0005, 0.0, None)

    def short_group_gain() -> float:
        """Measure the short group's gain against the long group.

        Returns
        -------
        gain : `float`
            The short group's gain.
        """
        reference_index, measurements = measure_exposure_group_gains(
            [short, long],
            [short_exposure, LONG_SECONDS],
            frame_counts=[100, 20],
            frame_noises=[10.0, 10.0],
            frame_zero_fractions=[0.9, 0.0],
            use_star_fluxes=False,
        )
        assert reference_index == 1
        assert measurements[0].measured
        assert not measurements[0].gain_rejected
        assert not measurements[0].nonlinear
        return measurements[0].gain

    assert short_group_gain() == pytest.approx(1.0, rel=0.02)
    # With no limit the same pixels are used, and the gain reads high.
    no_limit = SPECTRAL_TRUST_LIMIT.model_copy(update={"default": 5.0})
    monkeypatch.setattr(group_combination, "SPECTRAL_TRUST_LIMIT", no_limit)
    assert short_group_gain() > 1.05


def test_imaging_gains_are_measured_on_every_trusted_pixel() -> None:
    """An imaging stack has no spectral limit on its gain pixels."""
    images = make_groups(make_rates())
    *_, trusted_masks, _star_masks, gain_masks = _prepare_group_inputs(
        images, [SHORT_SECONDS, LONG_SECONDS], [1, 1], 0.95, [1.0, 1.0], None, None
    )
    for trusted, gain in zip(trusted_masks, gain_masks, strict=True):
        np.testing.assert_array_equal(trusted, gain)
    *_, limited_trusted, _stars, limited_gain = _prepare_group_inputs(
        images, [SHORT_SECONDS, LONG_SECONDS], [1, 1], 0.95, [1.0, 1.0], None, None, linear_limit=0.6
    )
    assert limited_gain[1].sum() < limited_trusted[1].sum()


def test_a_camera_gives_a_vertical_or_tilted_trail_geometry() -> None:
    """The ASI533MM geometry has a start, a length and a wide region."""
    geometry, find_zero_orders = trail_geometry_for_camera("ZWO ASI 533MM Pro")
    assert geometry.offset_px > 0
    assert geometry.length_px > geometry.offset_px
    assert geometry.region_half_width_px > geometry.box_half_width_px
    assert np.linalg.norm(geometry.dispersion_vector) == pytest.approx(1.0)
    assert callable(find_zero_orders)
