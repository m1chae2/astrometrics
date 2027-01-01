"""Tests of the point-source test that drops galaxy cores and knots.

Every test builds its own image with a fixed seed: Moffat stars (the shape of
a real star), small exponential disks convolved with the same shape (stand-ins
for galaxy cores and knots), and Gaussian noise of 1. The checks follow the
acceptance criteria of the test: disks are dropped and stars are kept above a
signal-to-noise ratio of about 10, both stay near a probability of 0.5 at very
low signal-to-noise, a saturated star is exempt, a saturated extended core is
tested, the fallback ladder (3 by 3 grid, one shape, no test) works, a
failure keeps every detection with a warning, and the saved detection list
(file version 5) keeps the dropped detections. A crowded field is checked on
its own: the local background keeps a star that sits in a broad glow, a
listed neighbor is fitted with the star, and the fit is one round that adds no
source of its own, so a bright star with a slightly different shape still
scores as a star. The work in worker processes is checked last: the cut into
blocks gives the numbers of one worker, and one set of processes serves every
test of a `point_source_worker_pool` block and stops at its end. A detection
below the fit's signal-to-noise floor is not fitted and keeps the prior. The
astrometry run's single search carries the close-pair list's scores to its
solving list. A cancelled run stops the shape build, the fits and the wait for
the workers. A spectrum image is never tested.

photutils fills a missing sample of a star shape by interpolating the whole
sample grid, which takes most of the time of these tests. `quick_gap_filling`
interpolates only the samples around the gap.
"""

import functools
import json
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from astropy.nddata import NDData
from astropy.table import Table
from photutils.psf import EPSFBuilder, epsf_builder, extract_stars
from scipy.ndimage import shift as subpixel_shift
from scipy.signal import fftconvolve

from astrometricslib import Astrometrics
from astrometricslib.foundation.run_abandonment import RunAbandonedError, RunAbandonment, bind_abandonment
from astrometricslib.foundation.run_bases import StarWidthEstimator, star_width_on_scale
from astrometricslib.models.quality.image_measurements import FoundStars
from astrometricslib.models.tuned_parameter import EvidenceStatus
from astrometricslib.pipelines.astrometry.pre_processing.source_detection import SourceDetector
from astrometricslib.pipelines.astrometry.processing import detections as detections_module
from astrometricslib.pipelines.astrometry.processing import point_source_test as point_source_module
from astrometricslib.pipelines.astrometry.processing import star_detection as star_detection_module
from astrometricslib.pipelines.astrometry.processing.detections import (
    DETECTIONS_FILE_VERSION,
    measure_detections_in_file,
    read_dropped_detections,
    save_run_detections,
)
from astrometricslib.pipelines.astrometry.processing.point_source_test import (
    STATUS_SATURATED,
    STATUS_TESTED,
    STATUS_UNTESTED,
    clear_point_source_cache,
    measure_star_width,
    point_source_settings,
    point_source_worker_pool,
    score_point_sources,
)
from astrometricslib.pipelines.astrometry.processing.star_detection import find_run_stars, find_unique_stars
from astrometricslib.pipelines.astrometry.processing.star_identifier import StarIdentifier
from astrometricslib.pipelines.shared.quality.test.star_shape_support import stand_in_measurer
from astrometricslib.pipelines.stacking.building_blocks import find_image_stars

FWHM = 3.0
SIZE = 450
SPACING = 22
SATURATION_LEVEL = 3000.0
SKY = 100.0


def _moffat(shape: tuple[int, int], x: float, y: float, fwhm: float = FWHM) -> np.ndarray:
    """Make a Moffat star (beta 3, FWHM 3 pixels unless given) that sums to 1.

    Returns
    -------
    star : `numpy.ndarray`
        The star on an image of the given shape.
    """
    alpha = fwhm / (2.0 * np.sqrt(2.0 ** (1.0 / 3.0) - 1.0))
    rows, columns = np.mgrid[0 : shape[0], 0 : shape[1]]
    profile = (1.0 + ((columns - x) ** 2 + (rows - y) ** 2) / alpha**2) ** -3.0
    return profile / profile.sum()


def _disk(
    shape: tuple[int, int], x: float, y: float, half_light: float, axis: float, angle: float
) -> np.ndarray:
    """Make an exponential disk convolved with the star shape; it sums to 1.

    Returns
    -------
    disk : `numpy.ndarray`
        The disk on an image of the given shape.
    """
    half = 50
    rows, columns = np.mgrid[-half : half + 1, -half : half + 1]
    along = columns * np.cos(angle) + rows * np.sin(angle)
    across = (-columns * np.sin(angle) + rows * np.cos(angle)) / axis
    kernel = np.exp(-np.hypot(along, across) / (half_light / 1.678))
    kernel /= kernel.sum()
    stamp = fftconvolve(_moffat((2 * half + 1, 2 * half + 1), half, half), kernel, mode="same")
    stamp = subpixel_shift(stamp / stamp.sum(), (y - round(y), x - round(x)), order=3)
    image = np.zeros(shape)
    top, left = round(y) - half, round(x) - half
    rows_in = slice(max(top, 0), min(top + 2 * half + 1, shape[0]))
    columns_in = slice(max(left, 0), min(left + 2 * half + 1, shape[1]))
    image[rows_in, columns_in] = stamp[
        rows_in.start - top : rows_in.stop - top, columns_in.start - left : columns_in.stop - left
    ]
    return image


def _aperture_noise() -> float:
    """Give the noise of an aperture sum for pixel noise 1, in flux units.

    Returns
    -------
    noise : `float`
        The noise of the signal-to-noise aperture (radius 2.5 widths, ring 3.5
        to 5.5 widths): the flux that makes a signal-to-noise ratio of 1.
    """
    pixels = np.pi * (2.5 * FWHM) ** 2
    ring = np.pi * ((5.5 * FWHM) ** 2 - (3.5 * FWHM) ** 2)
    return float(np.sqrt(pixels * (1.0 + pixels / ring)))


def _scene(
    seed: int = 5,
    clean_per_cell: int = 18,
    empty_cell: tuple[int, int] | None = None,
    saturated: bool = False,
) -> tuple[np.ndarray, list[dict]]:
    """Build an image of clean stars, test stars, disks and faint objects.

    Parameters
    ----------
    seed : `int`, optional
        The random seed.
    clean_per_cell : `int`, optional
        How many bright isolated stars to put in each cell of the 3 by 3 grid.
    empty_cell : `tuple` [`int`, `int`], optional
        A cell (column, row) left without bright stars and test objects.
    saturated : `bool`, optional
        Add a saturated star and a saturated extended core, clipped at
        `SATURATION_LEVEL`.

    Returns
    -------
    image : `numpy.ndarray`
        The sky-subtracted image (sky 0, pixel noise 1).
    truth : `list` [`dict`]
        Each object: ``x``, ``y`` (0-based), ``kind`` (``"clean"``, ``"star"``,
        ``"disk"``, ``"faint_star"``, ``"faint_disk"``, ``"saturated_star"``,
        ``"saturated_core"``) and ``snr``.
    """
    generator = np.random.default_rng(seed)
    image = generator.normal(0.0, 1.0, (SIZE, SIZE))
    cells = [(i, j) for i in range(2, SIZE // SPACING - 1) for j in range(2, SIZE // SPACING - 1)]
    generator.shuffle(cells)
    third = SIZE / 3.0
    truth: list[dict] = []
    per_cell = np.zeros((3, 3), dtype=int)
    free: list[tuple[float, float]] = []
    for i, j in cells:
        x = i * SPACING + generator.uniform(-3, 3)
        y = j * SPACING + generator.uniform(-3, 3)
        cell = (int(x // third), int(y // third))
        if cell == empty_cell:
            continue
        if per_cell[cell[1], cell[0]] < clean_per_cell:
            per_cell[cell[1], cell[0]] += 1
            snr = 10 ** generator.uniform(np.log10(45), np.log10(250))
            image += snr * _aperture_noise() * _moffat(image.shape, x, y)
            truth.append({"x": x, "y": y, "kind": "clean", "snr": snr})
        else:
            free.append((x, y))
    kinds = ["star", "disk"] * 15 + ["faint_star", "faint_disk"] * 6
    for kind, (x, y) in zip(kinds, free, strict=False):
        faint = kind.startswith("faint")
        snr = generator.uniform(3.5, 6.0) if faint else 10 ** generator.uniform(np.log10(15), np.log10(150))
        flux = snr * _aperture_noise()
        if kind.endswith("star"):
            image += flux * _moffat(image.shape, x, y)
        else:
            half_light = generator.uniform(0.35, 1.0) * FWHM
            image += flux * _disk(
                image.shape, x, y, half_light, generator.uniform(0.4, 1.0), generator.uniform(0, np.pi)
            )
        truth.append({"x": x, "y": y, "kind": kind, "snr": snr})
    if saturated:
        star_x, star_y = free[-1]
        image += 2.0e5 * _moffat(image.shape, star_x, star_y)
        truth.append({"x": star_x, "y": star_y, "kind": "saturated_star", "snr": np.inf})
        core_x, core_y = free[-2]
        image += 3.0e8 * _disk(image.shape, core_x, core_y, 1.0 * FWHM, 1.0, 0.0)
        truth.append({"x": core_x, "y": core_y, "kind": "saturated_core", "snr": np.inf})
        image = np.minimum(image, SATURATION_LEVEL)
    return image, truth


@functools.cache
def _shared_scene(seed: int) -> tuple[np.ndarray, list[dict]]:
    """Build a scene once and share it between the tests.

    Parameters
    ----------
    seed : `int`
        The random seed, as for `_scene`.

    Returns
    -------
    image, truth
        As `_scene`. Copy the image before changing it.
    """
    return _scene(seed=seed)


def _sources(truth: list[dict]) -> list[dict]:
    """Make the detection list of a scene: one source at each true position.

    Returns
    -------
    sources : `list` [`dict`]
        Dictionaries with ``x_centroid``, ``y_centroid`` and ``flux``.
    """
    return [{"x_centroid": item["x"], "y_centroid": item["y"], "flux": 1.0} for item in truth]


def _light_settings(patch: pytest.MonkeyPatch, **overrides: float) -> None:
    """Shrink the test's own sizes so that a test image builds in seconds.

    Parameters
    ----------
    patch : `pytest.MonkeyPatch`
        The patch that undoes the change.
    **overrides : `float`
        Parameter attribute names (lower case, without ``POINT_SOURCE_``) and
        their new values.
    """
    values = {"synthetic_disk_count": 400, "maximum_stars_per_cell": 14, "minimum_stars_per_cell": 10}
    values.update(overrides)
    for name, value in values.items():
        attribute = f"POINT_SOURCE_{name.upper()}"
        parameter = getattr(point_source_module, attribute)
        patch.setattr(point_source_module, attribute, parameter.model_copy(update={"default": value}))


def _fill_from_nearby(
    fill: Callable[..., np.ndarray], data: np.ndarray, mask: np.ndarray, **options: str
) -> np.ndarray:
    """Fill each missing sample from the samples around it.

    Parameters
    ----------
    fill : `~collections.abc.Callable`
        The function of photutils, which works on a whole grid.
    data, mask : `numpy.ndarray`
        The samples, and `True` where one is missing.
    **options : `str`
        Passed on to ``fill``.

    Returns
    -------
    filled : `numpy.ndarray`
        The samples without gaps.
    """
    if np.count_nonzero(mask) > 20:
        return fill(data, mask, **options)
    filled = np.array(data, dtype=float)
    reach = 10
    for row, column in np.argwhere(mask):
        top, left = max(row - reach, 0), max(column - reach, 0)
        near = np.s_[top : row + reach + 1, left : column + reach + 1]
        filled[row, column] = fill(data[near], mask[near], **options)[row - top, column - left]
    return filled


@pytest.fixture(scope="module", autouse=True)
def quick_gap_filling() -> Iterator[Callable[..., np.ndarray]]:
    """Make photutils fill the gaps of a star shape from nearby samples.

    Yields
    ------
    fill : `~collections.abc.Callable`
        The function of photutils.
    """
    fill = epsf_builder._interpolate_missing_data
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(epsf_builder, "_interpolate_missing_data", functools.partial(_fill_from_nearby, fill))
        yield fill


@pytest.fixture(scope="module")
def light_patch() -> Iterator[pytest.MonkeyPatch]:
    """Give a monkeypatch that lasts for the whole module.

    Yields
    ------
    patch : `pytest.MonkeyPatch`
        The patch, undone when the module's tests are done.
    """
    with pytest.MonkeyPatch.context() as patch:
        _light_settings(patch)
        yield patch


@pytest.fixture(scope="module")
def scored(light_patch: pytest.MonkeyPatch) -> dict:
    """Score the main scene once, with a known saturation level.

    Returns
    -------
    result : `dict`
        ``truth`` (the objects), ``scores`` (the `PointSourceScores`) and
        ``image``.
    """
    clear_point_source_cache()
    image, truth = _scene(saturated=True)
    scores = score_point_sources(image, _sources(truth), 1.0, FWHM, saturation_level=SATURATION_LEVEL)
    return {"truth": truth, "scores": scores, "image": image}


def _probabilities(scored: dict, kind: str, minimum_snr: float = 0.0) -> np.ndarray:
    """Pick the probabilities of one kind of object above a signal-to-noise.

    Parameters
    ----------
    scored : `dict`
        The `scored` fixture.
    kind : `str`
        The object kind.
    minimum_snr : `float`, optional
        The smallest true signal-to-noise ratio.

    Returns
    -------
    probabilities : `numpy.ndarray`
        The probabilities.
    """
    picks = [
        i for i, item in enumerate(scored["truth"]) if item["kind"] == kind and item["snr"] >= minimum_snr
    ]
    return scored["scores"].probability[picks]


def test_the_quick_gap_filling_agrees_with_photutils(
    quick_gap_filling: Callable[..., np.ndarray],
) -> None:
    """The values differ by less than the noise of a sample (0.002 here)."""
    star = _moffat((117, 117), 58.3, 57.6, fwhm=4 * FWHM)
    star += np.random.default_rng(2).normal(0.0, 0.002 * star.max(), star.shape)
    mask = np.zeros(star.shape, dtype=bool)
    mask[[60, 0, 116, 40], [57, 50, 116, 116]] = True
    whole = quick_gap_filling(star, mask, method="cubic")
    quick = epsf_builder._interpolate_missing_data(star, mask, method="cubic")
    assert np.array_equal(quick[~mask], star[~mask])
    assert np.allclose(quick[mask], whole[mask], rtol=0.0, atol=1e-3 * star.max())


def test_a_grid_of_star_shapes_is_built_when_every_cell_has_clean_stars(scored: dict) -> None:
    """The first rung of the ladder is the 3 by 3 grid, with no warning."""
    assert scored["scores"].method == "grid"
    assert scored["scores"].warning is None


def test_disks_are_dropped_and_stars_are_kept_above_a_signal_to_noise_of_ten(scored: dict) -> None:
    """Disks fall below the drop probability; stars stay above it."""
    threshold = float(point_source_module.POINT_SOURCE_DROP_PROBABILITY.default)
    disks = _probabilities(scored, "disk", 20.0)
    stars = _probabilities(scored, "star", 12.0)
    clean = _probabilities(scored, "clean")
    # Of the 12 disks, a barely extended one (half-light radius near 0.35 star
    # widths) fits almost as well as a star, so a few stay.
    assert np.mean(disks < threshold) >= 0.8
    assert np.mean(stars >= threshold) >= 0.95
    assert np.mean(clean >= threshold) >= 0.98
    assert np.median(stars) > 0.8
    assert np.median(disks) < 0.01


def test_probabilities_stay_near_one_half_at_very_low_signal_to_noise(scored: dict) -> None:
    """Faint objects stay near the prior, fitted or not."""
    threshold = float(point_source_module.POINT_SOURCE_DROP_PROBABILITY.default)
    faint = np.concatenate([_probabilities(scored, "faint_star"), _probabilities(scored, "faint_disk")])
    assert np.all(faint >= threshold)
    assert 0.25 < float(np.median(faint)) < 0.85


def test_a_detection_below_the_fit_floor_is_not_fitted_and_keeps_the_prior(scored: dict) -> None:
    """Below the floor a detection is untested at the prior; above, fitted."""
    scores = scored["scores"]
    floor = float(point_source_module.POINT_SOURCE_FIT_MINIMUM_SIGNAL_TO_NOISE.default)
    prior = float(point_source_module.POINT_SOURCE_PRIOR.default)
    # The saturated objects have their own rules (see the tests below).
    unsaturated = np.array([not item["kind"].startswith("saturated") for item in scored["truth"]])
    below = np.flatnonzero(unsaturated & np.isfinite(scores.snr) & (scores.snr < floor))
    assert below.size > 0
    assert np.all(scores.probability[below] == prior)
    assert np.all(np.isnan(scores.qfit[below])) and np.all(np.isnan(scores.cfit[below]))
    assert {scores.status[index] for index in below} == {STATUS_UNTESTED}
    faint_above = [
        index
        for index, item in enumerate(scored["truth"])
        if item["kind"].startswith("faint") and scores.snr[index] >= floor
    ]
    assert faint_above
    assert all(scores.status[index] == STATUS_TESTED for index in faint_above)


def test_a_detection_below_the_fit_floor_is_fitted_when_the_floor_is_lowered(
    scored: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The floor alone keeps the faint detections from the fit."""
    parameter = point_source_module.POINT_SOURCE_FIT_MINIMUM_SIGNAL_TO_NOISE
    floor = float(parameter.default)
    monkeypatch.setattr(
        point_source_module,
        "POINT_SOURCE_FIT_MINIMUM_SIGNAL_TO_NOISE",
        parameter.model_copy(update={"default": 0.0}),
    )
    image, truth = scored["image"], scored["truth"]
    scores = score_point_sources(image, _sources(truth), 1.0, FWHM, saturation_level=SATURATION_LEVEL)
    unsaturated = np.array([not item["kind"].startswith("saturated") for item in truth])
    below = np.flatnonzero(unsaturated & np.isfinite(scores.snr) & (scores.snr > 0) & (scores.snr < floor))
    assert below.size > 0
    assert all(scores.status[index] == STATUS_TESTED for index in below)
    assert np.all(np.isfinite(scores.qfit[below]))


def test_the_fit_floor_is_a_measured_setting_of_the_test() -> None:
    """The floor records where it was measured and is part of the settings."""
    parameter = point_source_module.POINT_SOURCE_FIT_MINIMUM_SIGNAL_TO_NOISE
    assert parameter.status is EvidenceStatus.MEASURED
    assert parameter.measured_on == ("M 27",)
    assert point_source_settings()[parameter.name] == parameter.default


def test_each_score_has_the_fit_numbers_and_a_status(scored: dict) -> None:
    """A tested detection has finite qfit, cfit and signal-to-noise."""
    scores = scored["scores"]
    index = next(i for i, item in enumerate(scored["truth"]) if item["kind"] == "clean")
    assert scores.status[index] == STATUS_TESTED
    assert np.isfinite(scores.qfit[index]) and np.isfinite(scores.cfit[index])
    assert scores.snr[index] == pytest.approx(scored["truth"][index]["snr"], rel=0.25)


def test_a_saturated_star_is_exempt_and_kept(scored: dict) -> None:
    """A clipped star with a small flat top is exempt, at probability 0.5."""
    index = next(i for i, item in enumerate(scored["truth"]) if item["kind"] == "saturated_star")
    assert scored["scores"].status[index] == STATUS_SATURATED
    assert scored["scores"].probability[index] == pytest.approx(0.5)


def test_a_saturated_extended_core_is_tested_and_dropped(scored: dict) -> None:
    """A clipped core with a flat top wider than any star's is not exempt."""
    index = next(i for i, item in enumerate(scored["truth"]) if item["kind"] == "saturated_core")
    assert scored["scores"].status[index] == STATUS_TESTED
    assert scored["scores"].probability[index] < float(
        point_source_module.POINT_SOURCE_DROP_PROBABILITY.default
    )


def test_an_unknown_saturation_level_exempts_nothing(scored: dict) -> None:
    """With no saturation level, the clipped star is tested, not exempted."""
    image, truth = scored["image"], scored["truth"]
    scores = score_point_sources(image, _sources(truth), 1.0, FWHM, saturation_level=None)
    index = next(i for i, item in enumerate(truth) if item["kind"] == "saturated_star")
    assert scores.status[index] == STATUS_TESTED
    assert STATUS_SATURATED not in scores.status


def test_a_cell_with_too_few_clean_stars_falls_back_to_one_star_shape(
    light_patch: pytest.MonkeyPatch,
) -> None:
    """With one cell short of stars, one shape serves the image."""
    clear_point_source_cache()
    image, truth = _scene(seed=7, empty_cell=(0, 0))
    scores = score_point_sources(image, _sources(truth), 1.0, FWHM)
    assert scores.method == "single"
    assert scores.warning is not None and "same over the whole image" in scores.warning
    clean = [i for i, item in enumerate(truth) if item["kind"] == "clean"]
    assert np.mean(scores.probability[clean] >= 0.05) >= 0.97


def test_too_few_clean_stars_means_no_test_and_every_detection_kept(light_patch: pytest.MonkeyPatch) -> None:
    """With too few clean stars for any shape, nothing is tested."""
    clear_point_source_cache()
    image, truth = _scene(seed=9, clean_per_cell=1)
    scores = score_point_sources(image, _sources(truth), 1.0, FWHM)
    assert scores.method == "none"
    assert scores.warning is not None and "not tested" in scores.warning
    assert np.allclose(scores.probability, 0.5)
    assert set(scores.status) == {STATUS_UNTESTED}


@pytest.fixture(scope="module")
def crowd() -> dict:
    """Build a field of clean stars, one star to test and a star shape.

    Returns
    -------
    result : `dict`
        ``image`` (noise 1 and 63 clean stars), ``epsf`` (the star shape built
        from the clean stars) and ``glow`` (a broad pedestal of the light of
        unresolved stars, to add).
    """
    generator = np.random.default_rng(3)
    size = 300
    image = generator.normal(0.0, 1.0, (size, size))
    rows, columns = np.mgrid[0:size, 0:size]
    glow = 4.0 * np.exp(-((columns - 150) ** 2 + (rows - 150) ** 2) / (2 * 60.0**2))
    clean = [(40 + 30 * i, 40 + 30 * j) for i in range(8) for j in range(8) if (i, j) != (3, 3)]
    for x, y in clean:
        image += (
            120
            * _aperture_noise()
            * _moffat(image.shape, x + generator.uniform(-0.4, 0.4), y + generator.uniform(-0.4, 0.4))
        )
    epsf = point_source_module._build_epsf(image, np.array(clean, dtype=float), FWHM)
    return {"image": image, "epsf": epsf, "glow": glow}


def _crowd_qfit_times_snr(crowd: dict, glow: bool, neighbor_flux_snr: float | None) -> tuple[float, int]:
    """Fit the star at (150, 150) of the crowd and give qfit times its S/N.

    Parameters
    ----------
    crowd : `dict`
        The `crowd` fixture.
    glow : `bool`
        Add the broad pedestal.
    neighbor_flux_snr : `float` or `None`
        Signal-to-noise of an unlisted neighbor 4.5 px to the right, or `None`.

    Returns
    -------
    qfit_times_snr : `float`
        The fit residual times the signal-to-noise ratio; about 5 for a clean
        star, much more when light is left out of the fit.
    count : `int`
        How many rows the fit returned.
    """
    image = crowd["image"] + (crowd["glow"] if glow else 0.0)
    image = image + 100 * _aperture_noise() * _moffat(image.shape, 150.0, 150.0)
    if neighbor_flux_snr is not None:
        image = image + neighbor_flux_snr * _aperture_noise() * _moffat(image.shape, 154.5, 150.0)
    positions = np.array([[150.0, 150.0]])
    snr, _, _ = point_source_module._ring_statistics(image, positions, FWHM, 1.0)
    qfit, _ = point_source_module._fit(
        image, crowd["epsf"], positions, FWHM, 1.0, point_source_module._WorkerPool(1)
    )
    return float(qfit[0] * snr[0]), len(qfit)


def test_the_local_background_keeps_a_star_in_a_crowd_s_glow(crowd: dict) -> None:
    """A broad pedestal under a star leaves its qfit at the noise level."""
    clear, _ = _crowd_qfit_times_snr(crowd, glow=False, neighbor_flux_snr=None)
    in_glow, _ = _crowd_qfit_times_snr(crowd, glow=True, neighbor_flux_snr=None)

    # Without a local background the same star reads about 19 here (the
    # pedestal is residual light), which is more than the noise allows.
    assert clear < 8.0
    assert in_glow < 8.0


def test_each_detection_is_fitted_in_one_round_without_a_residual_search(crowd: dict) -> None:
    """The fit finds no new source; an unlisted neighbor stays in qfit."""
    value, count = _crowd_qfit_times_snr(crowd, glow=True, neighbor_flux_snr=60.0)

    # A second round that searched the residual would fit the neighbor and
    # read below 12 here. One round leaves its light in the star's qfit.
    assert value > 30.0
    assert count == 1


def test_a_listed_neighbor_is_not_fitted_together_with_the_star(crowd: dict) -> None:
    """Two listed detections 4.5 pixels apart are fitted one by one."""
    image = crowd["image"] + crowd["glow"]
    image = image + 100 * _aperture_noise() * _moffat(image.shape, 150.0, 150.0)
    image = image + 60.0 * _aperture_noise() * _moffat(image.shape, 154.5, 150.0)
    positions = np.array([[150.0, 150.0], [154.5, 150.0]])
    snr, _, _ = point_source_module._ring_statistics(image, positions, FWHM, 1.0)
    qfit, _ = point_source_module._fit(
        image, crowd["epsf"], positions, FWHM, 1.0, point_source_module._WorkerPool(1)
    )

    assert len(qfit) == 2
    # A joint fit read below 12 here; alone, the neighbor's light stays.
    assert float(qfit[0] * snr[0]) > 12.0


def test_a_bright_isolated_star_with_a_slightly_different_shape_is_a_point_source(
    scored: dict,
) -> None:
    """A bright star 3% wider than the image's star shape scores as a star.

    The image's clean stars set the star shape. A real star never matches it
    exactly, and on a bright star even a small mismatch is far above the
    noise. Fitted in one round, the star keeps its probability; a search of
    the residual would find false sources inside the star's own profile.
    """
    image, truth = scored["image"].copy(), scored["truth"]
    taken = np.array([(item["x"], item["y"]) for item in truth])
    grid = np.array([(x, y) for x in range(40, SIZE - 40, 3) for y in range(40, SIZE - 40, 3)], dtype=float)
    distance = np.min(np.hypot(*(grid[:, None, :] - taken[None, :, :]).transpose(2, 0, 1)), axis=1)
    x, y = grid[int(np.argmax(distance))] + 0.3
    assert distance.max() > 15.0
    image += 1000.0 * _aperture_noise() * _moffat(image.shape, x, y, fwhm=1.03 * FWHM)
    sources = [*_sources(truth), {"x_centroid": x, "y_centroid": y, "flux": 1.0}]

    scores = score_point_sources(image, sources, 1.0, FWHM, saturation_level=SATURATION_LEVEL)

    assert scores.status[-1] == STATUS_TESTED
    assert scores.snr[-1] > 300.0
    assert scores.probability[-1] > 0.5


def test_a_failure_keeps_every_detection_with_a_warning(
    light_patch: pytest.MonkeyPatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed star-shape build raises nothing; all stay, with a warning."""

    def fail(*args: object, **kwargs: object) -> None:
        """Fail the way a bad fit does.

        Raises
        ------
        ValueError
            Always.
        """
        raise ValueError("the fit did not converge")

    clear_point_source_cache()
    monkeypatch.setattr(point_source_module, "_build_epsf", fail)
    image, truth = _scene(seed=11)
    scores = score_point_sources(image, _sources(truth), 1.0, FWHM)
    assert np.allclose(scores.probability, 0.5)
    assert scores.warning is not None and "failed" in scores.warning
    assert set(scores.status) == {STATUS_UNTESTED}


def test_an_empty_list_and_a_bad_width_do_not_raise() -> None:
    """An empty list and an unusable star width give no error."""
    image = np.zeros((50, 50))
    assert len(score_point_sources(image, [], 1.0, FWHM).probability) == 0
    scores = score_point_sources(image, [{"x_centroid": 10.0, "y_centroid": 10.0}], 1.0, float("nan"))
    assert scores.probability[0] == pytest.approx(0.5)
    assert scores.warning is not None


def _write_stack(path: Path, image: np.ndarray, frame_filter: str | None = None) -> np.ndarray:
    """Write the scene as a stack with a sky level, as a float32 FITS file.

    Returns
    -------
    raw : `numpy.ndarray`
        The pixels that were written, as 64-bit floats.
    """
    raw = (image + SKY).astype(np.float32)
    header = fits.Header()
    header["STACKCNT"] = 4
    if frame_filter is not None:
        header["FILTER"] = frame_filter
    fits.PrimaryHDU(raw, header=header).writeto(path)
    return raw.astype(float)


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory, light_patch: pytest.MonkeyPatch) -> dict:
    """Write one stack of disks and stars, and search it with the finder.

    Returns
    -------
    result : `dict`
        ``path``, ``raw`` (the pixels), ``truth``, and the finder's output:
        ``kept`` and ``report`` (the detector's `PointSourceReport`).
    """
    folder = tmp_path_factory.mktemp("stack")
    clear_point_source_cache()
    image, truth = _shared_scene(13)
    image = image.copy()
    path = folder / "Scene_Stacked.fits"
    raw = _write_stack(path, image)
    detector = SourceDetector(keep_close_pairs=True)
    _, kept = find_unique_stars(detector, raw, with_radius=False)
    return {
        "path": path,
        "raw": raw,
        "truth": truth,
        "kept": kept,
        "report": detector.last_point_source_report,
    }


def _near(sources: list[dict], x: float, y: float, tolerance: float = 2.0) -> dict | None:
    """Find the detection nearest a true position.

    Returns
    -------
    source : `dict` or `None`
        The detection within the tolerance, or `None`.
    """
    best = min(
        sources,
        key=lambda source: (source["x_centroid"] - x) ** 2 + (source["y_centroid"] - y) ** 2,
        default=None,
    )
    if best is None:
        return None
    distance = np.hypot(best["x_centroid"] - x, best["y_centroid"] - y)
    return best if distance <= tolerance else None


def test_the_finder_drops_disks_and_keeps_stars_with_their_scores(stack: dict) -> None:
    """Bright disks are dropped; stars stay and carry `point_source`."""
    report = stack["report"]
    assert report.method == "grid"
    assert report.dropped
    assert any("dropped as extended" in warning for warning in report.warnings)
    for source in stack["kept"]:
        assert set(source["point_source"]) == {"probability", "qfit", "cfit", "snr", "status"}
        assert all(
            value is None or isinstance(value, (float, str)) for value in source["point_source"].values()
        )
    bright_disks = [item for item in stack["truth"] if item["kind"] == "disk" and item["snr"] >= 40]
    dropped_disks = [item for item in bright_disks if _near(report.dropped, item["x"], item["y"]) is not None]
    assert len(dropped_disks) >= 0.8 * len(bright_disks)
    bright_stars = [
        item for item in stack["truth"] if item["kind"] in ("star", "clean") and item["snr"] >= 40
    ]
    kept_stars = [item for item in bright_stars if _near(stack["kept"], item["x"], item["y"]) is not None]
    assert len(kept_stars) >= 0.95 * len(bright_stars)
    assert all(source["point_source"]["status"] == "dropped" for source in report.dropped)
    assert all("extended" in source["drop_reason"] for source in report.dropped)


def test_the_single_search_carries_the_viewing_scores_to_the_solving_list(stack: dict) -> None:
    """The run's one search gives the viewing list and scores its solving list.

    The viewing list is the close-pair finder's list, with the same scores.
    Each solving detection takes the score of the viewing detection at its
    position, and is dropped when that detection is.
    """
    detector = SourceDetector()
    found = find_run_stars(detector, stack["raw"])
    viewing = found.viewing
    assert [(s["x_centroid"], s["y_centroid"]) for s in viewing.sources] == [
        (s["x_centroid"], s["y_centroid"]) for s in stack["kept"]
    ]
    assert [s["point_source"] for s in viewing.sources] == [s["point_source"] for s in stack["kept"]]
    assert len(viewing.report.dropped) == len(stack["report"].dropped)

    by_position = {
        (s["x_centroid"], s["y_centroid"]): s["point_source"]
        for s in viewing.sources + viewing.report.dropped
    }
    for source in found.unique_sources:
        entry = by_position[source["x_centroid"], source["y_centroid"]]
        assert source["point_source"]["probability"] == entry["probability"]
    report = detector.last_point_source_report
    assert report.method == "grid"
    assert report.dropped
    for source in report.dropped:
        assert by_position[source["x_centroid"], source["y_centroid"]]["status"] == "dropped"
    _, solving = find_unique_stars(SourceDetector(), stack["raw"], test_point_sources=False)
    assert len(found.unique_sources) + len(report.dropped) == len(solving)


def test_the_run_saves_the_viewing_list_it_found_without_searching_again(
    stack: dict, private_cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Saving the run's viewing list writes what a new search would write."""
    found = find_run_stars(SourceDetector(), stack["raw"])

    def no_search(*_args: object, **_keywords: object) -> None:
        """Fail: the stars must not be searched for again.

        Raises
        ------
        AssertionError
            Always.
        """
        raise AssertionError("searched again")

    with monkeypatch.context() as patch:
        patch.setattr(detections_module, "find_unique_stars", no_search)
        assert save_run_detections(str(stack["path"]), found.viewing)
    sidecar = stack["path"].with_name("Scene_Stacked_detections.json")
    record = json.loads(sidecar.read_text(encoding="utf-8"))
    measurement, dropped = detections_module._find_detections(str(stack["path"]))
    assert record["measurement"] == json.loads(measurement.model_dump_json())
    assert record["dropped"] == dropped


def test_the_raw_finder_keeps_everything_and_adds_no_scores(stack: dict) -> None:
    """With `test_point_sources=False` nothing is dropped or scored."""
    detector = SourceDetector(keep_close_pairs=True)
    _, raw_list = find_unique_stars(detector, stack["raw"], with_radius=False, test_point_sources=False)
    assert detector.last_point_source_report is None
    assert all("point_source" not in source for source in raw_list)
    assert len(raw_list) == len(stack["kept"]) + len(stack["report"].dropped)


@pytest.fixture(autouse=True)
def star_width_without_siril(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the scene the width its stars were drawn with.

    Every test gets it, because one test saves a star list that a later one
    reads.
    """
    monkeypatch.setattr(detections_module, "measure_star_shapes", stand_in_measurer(lambda path: FWHM))


@pytest.fixture
def private_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the app's scratch folder at an empty folder.

    Returns
    -------
    folder : `pathlib.Path`
        The scratch folder.
    """
    folder = tmp_path / "scratch"
    folder.mkdir()
    monkeypatch.setattr(detections_module, "scratch_directory", lambda: str(folder))
    return folder


def test_the_saved_list_is_version_5_and_keeps_the_dropped_detections(
    stack: dict, private_cache: Path
) -> None:
    """The saved list holds the kept stars, the dropped ones and the scores."""
    assert DETECTIONS_FILE_VERSION == 5
    assert save_run_detections(str(stack["path"]))
    sidecar = stack["path"].with_name("Scene_Stacked_detections.json")
    record = json.loads(sidecar.read_text(encoding="utf-8"))
    assert record["version"] == 5
    assert "point_source_test" in record["finder_settings"]
    assert record["dropped"]
    first = record["dropped"][0]
    assert set(first) == {"x", "y", "flux", "point_source", "reason"}
    assert first["point_source"]["status"] == "dropped"
    assert first["point_source"]["probability"] < 0.05
    loaded = measure_detections_in_file(str(stack["path"]))
    assert isinstance(loaded, FoundStars)
    assert loaded.star_count == len(record["measurement"]["stars"])
    assert all(star.point_source is not None for star in loaded.stars)
    assert read_dropped_detections(str(stack["path"])) == record["dropped"]
    # Dropped detections are not in the star list.
    kept_positions = {(round(star.x, 1), round(star.y, 1)) for star in loaded.stars}
    assert not any((round(item["x"], 1), round(item["y"], 1)) in kept_positions for item in record["dropped"])


def test_a_changed_point_source_setting_makes_the_saved_list_stale(
    stack: dict, private_cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The point-source settings are part of the saved list's stamp."""
    save_run_detections(str(stack["path"]))
    assert detections_module._load_saved(
        str(stack["path"]), str(stack["path"].with_name("Scene_Stacked_detections.json"))
    )
    parameter = point_source_module.POINT_SOURCE_DROP_PROBABILITY
    monkeypatch.setattr(
        point_source_module, "POINT_SOURCE_DROP_PROBABILITY", parameter.model_copy(update={"default": 0.2})
    )
    assert (
        detections_module._load_saved(
            str(stack["path"]), str(stack["path"].with_name("Scene_Stacked_detections.json"))
        )
        is None
    )


def test_find_stars_gives_the_scores_the_star_width_and_the_circle(stack: dict, private_cache: Path) -> None:
    """`find_stars` of a path gives the saved search with scores."""
    found = Astrometrics().visualization.find_stars(str(stack["path"]))
    assert found is not None and found.finder == "astrometry"
    assert found.star_width_px == pytest.approx(star_width_on_scale(FWHM, StarWidthEstimator.STACK_SIRIL))
    assert found.aperture_radius_px is not None and found.aperture_radius_px > 0
    assert found.star_count == len(found.stars) > 0
    scores = found.stars[0].point_source
    assert scores is not None and scores.probability is not None and scores.probability >= 0.05
    assert scores.status in {STATUS_TESTED, STATUS_SATURATED, STATUS_UNTESTED}


def test_an_array_search_also_carries_the_scores(stack: dict) -> None:
    """A pixel array is searched at once and its stars carry scores."""
    found = find_image_stars(stack["raw"])
    assert found is not None
    assert found.star_width_px is None and found.aperture_radius_px is None
    assert all(star.point_source is not None for star in found.stars)


def test_a_star_width_is_not_measured_on_an_image_that_is_not_a_2d_array() -> None:
    """An image the width cannot be read from gives `None`, not an error."""
    sources = [{"x_centroid": 10.0 * index, "y_centroid": 10.0 * index} for index in range(1, 9)]

    assert measure_star_width(None, sources, FWHM) is None  # type: ignore[arg-type]
    assert measure_star_width(np.zeros(100), sources, FWHM) is None


class _InProcessExecutor:
    """Stand in for the process pool: run each task here, count the calls."""

    started = 0
    mapped = 0

    def __init__(self, *args: object, **kwargs: object) -> None:
        """Count one pool started."""
        type(self).started += 1

    def submit(self, function: Callable[..., object], *arguments: object) -> Future:
        """Run the task here, as a pool would in another process, and count it.

        Returns
        -------
        future : `concurrent.futures.Future`
            Holding the task's result, or its error.
        """
        type(self).mapped += 1
        future: Future = Future()
        try:
            future.set_result(function(*arguments))
        except (ValueError, RuntimeError) as error:
            future.set_exception(error)
        return future

    def terminate_workers(self) -> None:
        """Do nothing: there are no processes."""

    def shutdown(self, **kwargs: object) -> None:
        """Do nothing: there is nothing to stop."""


def _score_scene(workers: int, monkeypatch: pytest.MonkeyPatch, executor: type | None = None) -> tuple:
    """Score the same scene with a worker count, cutting every fit into blocks.

    Parameters
    ----------
    workers : `int`
        The worker count the test is told to use.
    monkeypatch : `pytest.MonkeyPatch`
        The patch that undoes the changes.
    executor : `type`, optional
        A stand-in for `ProcessPoolExecutor`.

    Returns
    -------
    scores : `PointSourceScores`
        The scores.
    """
    clear_point_source_cache()
    monkeypatch.setattr(point_source_module, "_worker_count", lambda: workers)
    monkeypatch.setattr(point_source_module, "_SOURCES_PER_BLOCK", 40)
    if executor is not None:
        monkeypatch.setattr(point_source_module, "ProcessPoolExecutor", executor)
    image, truth = _shared_scene(13)
    return score_point_sources(image, _sources(truth), 1.0, FWHM)


@pytest.fixture(scope="module")
def serial_run(light_patch: pytest.MonkeyPatch) -> dict:
    """Score the shared scene once with one worker, for the tests below.

    The run uses the in-process stand-in pool, so the count of pools started
    is kept to show that one worker starts none.

    Returns
    -------
    result : `dict`
        ``scores`` (the `PointSourceScores`) and ``started`` (pools started).
    """
    with pytest.MonkeyPatch.context() as patch:
        _InProcessExecutor.started = 0
        scores = _score_scene(1, patch, _InProcessExecutor)
        return {"scores": scores, "started": _InProcessExecutor.started}


def test_one_worker_starts_no_pool(serial_run: dict) -> None:
    """With one worker nothing is sent to another process."""
    assert serial_run["started"] == 0
    assert serial_run["scores"].method == "grid"


def test_the_numbers_do_not_depend_on_the_worker_count(
    serial_run: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Blocks cut for several workers give the very numbers of one worker."""
    serial = serial_run["scores"]
    _InProcessExecutor.started = _InProcessExecutor.mapped = 0
    parallel = _score_scene(3, monkeypatch, _InProcessExecutor)
    assert _InProcessExecutor.started == 1 and _InProcessExecutor.mapped >= 3
    assert parallel.method == serial.method == "grid"
    assert np.array_equal(parallel.probability, serial.probability)
    assert np.array_equal(parallel.qfit, serial.qfit, equal_nan=True)
    assert parallel.status == serial.status


def test_a_short_clean_star_list_in_small_blocks_gives_one_set_of_numbers(
    crowd: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Small blocks spread a short list over the workers, same numbers.

    The 63 clean stars of the crowd are about the size of a clean-star list
    cut by `_CLEAN_SOURCES_PER_BLOCK`: blocks of 20 make 3 blocks, and the
    numbers of one worker and of three are the same.
    """
    image = crowd["image"]
    positions = np.array(
        [(40 + 30 * i, 40 + 30 * j) for i in range(8) for j in range(8) if (i, j) != (3, 3)], float
    )
    task_counts: list[int] = []

    original_map = point_source_module._WorkerPool.map

    def counting_map(self: object, function: Callable, tasks: list) -> list:
        """Record the task count and run the tasks as usual.

        Returns
        -------
        results : `list`
            The results in task order.
        """
        if self.parallel:  # type: ignore[attr-defined]
            task_counts.append(len(tasks))
        return original_map(self, function, tasks)  # type: ignore[arg-type]

    monkeypatch.setattr(point_source_module._WorkerPool, "map", counting_map)
    monkeypatch.setattr(point_source_module, "ProcessPoolExecutor", _InProcessExecutor)
    serial = point_source_module._fit(
        image, crowd["epsf"], positions, FWHM, 1.0, point_source_module._WorkerPool(1), sources_per_block=20
    )
    parallel = point_source_module._fit(
        image, crowd["epsf"], positions, FWHM, 1.0, point_source_module._WorkerPool(3), sources_per_block=20
    )
    assert task_counts == [len(positions) // 20]
    assert np.array_equal(parallel[0], serial[0], equal_nan=True)
    assert np.array_equal(parallel[1], serial[1], equal_nan=True)

    # The block count follows the block size: blocks of 10 make 6 blocks, and
    # the default size (150) fits the whole short list as one.
    task_counts.clear()
    point_source_module._fit(
        image, crowd["epsf"], positions, FWHM, 1.0, point_source_module._WorkerPool(3), sources_per_block=10
    )
    point_source_module._fit(image, crowd["epsf"], positions, FWHM, 1.0, point_source_module._WorkerPool(3))
    assert task_counts == [len(positions) // 10]


@pytest.mark.spawns_processes
def test_real_worker_processes_give_the_numbers_of_one_worker(
    light_patch: pytest.MonkeyPatch,
    quick_gap_filling: Callable[..., np.ndarray],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two spawned processes give the very numbers of one worker.

    A spawned process does not have the quick gap filling, so this process
    goes without it here too.
    """
    monkeypatch.setattr(epsf_builder, "_interpolate_missing_data", quick_gap_filling)
    serial = _score_scene(1, monkeypatch)
    parallel = _score_scene(2, monkeypatch)
    assert np.array_equal(parallel.probability, serial.probability)
    assert np.array_equal(parallel.cfit, serial.cfit, equal_nan=True)


def test_a_failure_in_a_worker_keeps_every_detection_with_a_warning(
    light_patch: pytest.MonkeyPatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error raised by a worker's task leaves every detection untested."""

    class FailingExecutor(_InProcessExecutor):
        """A pool whose tasks fail."""

        def submit(self, function: Callable[..., object], *arguments: object) -> Future:
            """Fail the way a worker's bad fit does.

            Raises
            ------
            ValueError
                Always.
            """
            raise ValueError("the worker's fit did not converge")

    scores = _score_scene(2, monkeypatch, FailingExecutor)
    assert np.allclose(scores.probability, 0.5)
    assert scores.warning is not None and "failed" in scores.warning
    assert set(scores.status) == {STATUS_UNTESTED}


def test_a_pool_that_cannot_run_falls_back_to_this_process(
    serial_run: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the workers die at start, the numbers are made here, the same."""
    from concurrent.futures.process import BrokenProcessPool

    class BrokenExecutor(_InProcessExecutor):
        """A pool whose workers cannot start."""

        def submit(self, function: Callable[..., object], *arguments: object) -> Future:
            """Fail the way a pool of dead workers does.

            Raises
            ------
            BrokenProcessPool
                Always.
            """
            raise BrokenProcessPool("a worker stopped")

    serial = serial_run["scores"]
    fallback = _score_scene(3, monkeypatch, BrokenExecutor)
    assert np.array_equal(fallback.probability, serial.probability)
    assert STATUS_TESTED in fallback.status


def test_the_worker_setting_never_nests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One in tests; the setting reaches the sizing; none in a worker."""
    from astrometricslib.foundation.config import AppConfiguration
    from astrometricslib.utilities import concurrency

    assert point_source_module._worker_count() == 1
    asked: list[tuple[str, str]] = []

    def fake_resolve(outer: str, inner: str) -> concurrency.WorkerCounts:
        """Record the settings and answer 3 inner workers.

        Returns
        -------
        counts : `concurrency.WorkerCounts`
            One outer and three inner workers.
        """
        asked.append((outer, inner))
        return concurrency.WorkerCounts(outer_worker_count=1, inner_worker_count=3)

    monkeypatch.setattr(concurrency, "resolve_worker_counts", fake_resolve)
    monkeypatch.setattr(AppConfiguration, "get_workers_per_job", lambda self: "auto")
    assert point_source_module._worker_count() == 3
    assert asked == [("1", "auto")]
    monkeypatch.setattr(point_source_module.multiprocessing, "parent_process", lambda: object())
    assert point_source_module._worker_count() == 1


class _CountingExecutor(_InProcessExecutor):
    """The in-process stand-in that also counts warm-up tasks and stops."""

    submitted = 0
    stopped = 0

    def submit(self, function: Callable[..., object], *arguments: object) -> Future:
        """Run a task here and count it.

        Returns
        -------
        future : `concurrent.futures.Future`
            Holding the task's result.
        """
        type(self).submitted += 1
        return super().submit(function, *arguments)

    def shutdown(self, **kwargs: object) -> None:
        """Count one stop."""
        type(self).stopped += 1


@pytest.fixture
def counting_pool(monkeypatch: pytest.MonkeyPatch) -> type[_CountingExecutor]:
    """Use the counting stand-in for 3 workers, with fresh counts.

    Returns
    -------
    executor : `type`
        The stand-in class, whose counts the test reads.
    """
    monkeypatch.setattr(point_source_module, "_worker_count", lambda: 3)
    monkeypatch.setattr(point_source_module, "ProcessPoolExecutor", _CountingExecutor)
    _CountingExecutor.started = _CountingExecutor.submitted = _CountingExecutor.stopped = 0
    return _CountingExecutor


def _record_pools(monkeypatch: pytest.MonkeyPatch) -> list:
    """Replace the scoring work with a stand-in that notes the pool it gets.

    Returns
    -------
    pools : `list`
        One `_WorkerPool` per `score_point_sources` call.
    """
    pools: list = []

    def fake_score(image: object, sources: list, *args: object) -> object:
        """Note the pool, and give every detection the untested scores.

        Returns
        -------
        scores : `PointSourceScores`
            Untested scores.
        """
        pools.append(args[-1])
        return point_source_module._untested(len(sources), None)

    monkeypatch.setattr(point_source_module, "_score", fake_score)
    return pools


def test_one_pool_serves_every_test_of_a_block_and_stops_at_its_end(
    counting_pool: type[_CountingExecutor], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The block starts its processes early, shares them, and stops them."""
    pools = _record_pools(monkeypatch)
    sources = [{"x_centroid": 5.0, "y_centroid": 5.0}]
    with point_source_worker_pool():
        assert counting_pool.started == 1 and counting_pool.submitted == 3
        score_point_sources(np.zeros((10, 10)), sources, 1.0, FWHM)
        with point_source_worker_pool():
            score_point_sources(np.zeros((10, 10)), sources, 1.0, FWHM)
        assert counting_pool.stopped == 0
    assert counting_pool.started == 1 and counting_pool.stopped == 1
    assert pools[0] is pools[1]
    assert pools[0]._executor is None

    score_point_sources(np.zeros((10, 10)), sources, 1.0, FWHM)
    assert pools[2] is not pools[0]


def test_the_pool_of_a_block_stops_when_the_block_fails(
    counting_pool: type[_CountingExecutor], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error inside the block still stops the processes.

    Raises
    ------
    RuntimeError
        Inside the block, as a failing run does; the test expects it.
    """
    pools = _record_pools(monkeypatch)
    with pytest.raises(RuntimeError), point_source_worker_pool():
        score_point_sources(np.zeros((10, 10)), [{"x_centroid": 5.0, "y_centroid": 5.0}], 1.0, FWHM)
        raise RuntimeError("the run failed")
    assert counting_pool.stopped == 1
    assert pools[0]._executor is None
    assert point_source_module._shared_pool.get() is None


def test_a_block_with_one_worker_starts_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """With one worker the block starts no process at all."""
    monkeypatch.setattr(point_source_module, "ProcessPoolExecutor", _CountingExecutor)
    _CountingExecutor.started = 0
    with point_source_worker_pool():
        pass
    assert _CountingExecutor.started == 0


def _chain(count: int, start_x: float, y: float) -> np.ndarray:
    """Make positions in a row, each closer than the grouping distance.

    Returns
    -------
    positions : `numpy.ndarray`
        Zero-based (x, y), shape (count, 2); the spacing is 1.5 star widths,
        under the 2.6 of the grouping.
    """
    return np.array([(start_x + 1.5 * FWHM * index, y) for index in range(count)])


def test_a_chain_of_close_detections_is_fitted_one_by_one_with_no_grouper(
    crowd: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No joint fit is asked for; each detection of a long chain is fitted."""
    seen: list[object] = []
    original = point_source_module.PSFPhotometry

    def recording(*args: object, **kwargs: object) -> object:
        """Record the grouper that is asked for and build the real fitter.

        Returns
        -------
        photometry : `object`
            The photutils fitter.
        """
        seen.append(kwargs.get("grouper", "missing"))
        return original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(point_source_module, "PSFPhotometry", recording)
    chain = np.array([(30.0 + 4.0 * index, 150.0 + (index % 3)) for index in range(60)])

    qfit, cfit = point_source_module._fit(
        crowd["image"], crowd["epsf"], chain, FWHM, 1.0, point_source_module._WorkerPool(1)
    )

    assert seen == [None]
    assert np.all(np.isfinite(qfit)) and np.all(np.isfinite(cfit))


def _clean_fixture(crowd: dict, positions: np.ndarray) -> object:
    """Make the fixture of a crowd: only the clean stars' concentration is set.

    Returns
    -------
    fixture : `object`
        A `_Fixture` with the median and robust spread of the concentration
        of the given clean stars.
    """
    concentration = point_source_module._concentration(crowd["image"], positions, FWHM)
    median = float(np.median(concentration))
    sigma = float(1.4826 * np.median(np.abs(concentration - median)))
    return point_source_module._Fixture(
        method="grid", warning=None, concentration_median=median, concentration_sigma=sigma
    )


def test_a_bright_isolated_star_passes_without_a_fit_and_a_doubtful_one_does_not(crowd: dict) -> None:
    """Bright star-like detections pass; a wide one goes to the fit."""
    clean = np.array(
        [(40 + 30 * i, 40 + 30 * j) for i in range(8) for j in range(8) if (i, j) != (3, 3)], float
    )
    fixture = _clean_fixture(crowd, clean)
    image = crowd["image"].copy()
    wide = np.array([[150.0, 150.0]])
    image += 120 * _aperture_noise() * _moffat(image.shape, 150.0, 150.0, fwhm=2.5 * FWHM)
    positions = np.vstack([clean, wide])
    snr, _, _ = point_source_module._ring_statistics(image, positions, FWHM, 1.0)

    clear = point_source_module._clear_stars(
        image, positions, snr, FWHM, np.ones(len(positions), dtype=bool), fixture
    )

    assert clear[:-1].mean() > 0.5
    assert not clear[-1]
    assert np.all(snr[clear] >= point_source_module.POINT_SOURCE_PREPASS_MINIMUM_SIGNAL_TO_NOISE.default)


def test_a_detection_with_a_neighbor_in_its_fit_box_is_not_passed_without_a_fit(crowd: dict) -> None:
    """Only a detection alone in its fit box can pass without a fit."""
    clean = np.array(
        [(40 + 30 * i, 40 + 30 * j) for i in range(8) for j in range(8) if (i, j) != (3, 3)], float
    )
    fixture = _clean_fixture(crowd, clean)
    image = crowd["image"]
    snr, _, _ = point_source_module._ring_statistics(image, clean, FWHM, 1.0)
    everyone = np.ones(len(clean), dtype=bool)
    alone = point_source_module._clear_stars(image, clean, snr, FWHM, everyone, fixture)
    index = int(np.flatnonzero(alone)[0])

    close = np.vstack([clean, clean[index] + [4.0, 0.0]])
    snr_close = np.append(snr, snr[index])
    crowded = point_source_module._clear_stars(
        image, close, snr_close, FWHM, np.ones(len(close), dtype=bool), fixture
    )

    assert alone[index] and not crowded[index]


def test_the_prepass_gives_the_declared_probability_and_no_fit_numbers(
    light_patch: pytest.MonkeyPatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A detection passed without a fit has the set probability, no qfit."""
    clear_point_source_cache()
    image, truth = _shared_scene(13)

    def everything(
        image: np.ndarray,
        positions: np.ndarray,
        snr: np.ndarray,
        width: float,
        candidates: np.ndarray,
        fixture: object,
    ) -> np.ndarray:
        """Pass every candidate, as a very loose pre-pass would.

        Returns
        -------
        clear : `numpy.ndarray`
            The candidates.
        """
        return candidates

    monkeypatch.setattr(point_source_module, "_clear_stars", everything)

    scores = score_point_sources(image, _sources(truth), 1.0, FWHM)

    passed = np.isnan(scores.qfit) & (np.asarray(scores.status) == STATUS_TESTED)
    assert passed.sum() > 0
    assert np.allclose(
        scores.probability[passed], point_source_module.POINT_SOURCE_PREPASS_PROBABILITY.default
    )


def test_detections_whose_block_of_fits_failed_are_untested_and_the_warning_counts_them(
    light_patch: pytest.MonkeyPatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A block that timed out leaves its detections untested (warning)."""
    clear_point_source_cache()
    image, truth = _shared_scene(13)
    original = point_source_module._fit
    calls: list[int] = []

    def nothing_after_the_shape(
        image: np.ndarray, model: object, positions: np.ndarray, *args: object, **kwargs: object
    ) -> tuple:
        """Fit the clean stars as usual and give NaN for every later list.

        Returns
        -------
        result : `tuple`
            ``qfit`` and ``cfit``.
        """
        calls.append(len(positions))
        if len(calls) == 1:
            return original(image, model, positions, *args, **kwargs)  # type: ignore[arg-type]
        return np.full(len(positions), np.nan), np.full(len(positions), np.nan)

    monkeypatch.setattr(point_source_module, "_fit", nothing_after_the_shape)

    scores = score_point_sources(image, _sources(truth), 1.0, FWHM)

    assert scores.warning is not None
    assert "left untested as point sources" in scores.warning
    assert STATUS_UNTESTED in scores.status


def test_a_star_width_inflated_by_wide_bright_detections_is_measured_again_from_clean_stars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bright wide blobs (nebulosity) do not set the width of the test."""
    generator = np.random.default_rng(9)
    image = generator.normal(0.0, 1.0, (450, 450))
    grid = [(24 + 48 * i, 24 + 48 * j) for i in range(9) for j in range(9)]
    order = generator.permutation(len(grid))
    blobs, stars = [grid[i] for i in order[:30]], [grid[i] for i in order[30:]]
    for x, y in blobs:
        image += 400 * _aperture_noise() * _moffat(image.shape, x, y, fwhm=8.0)
    for x, y in stars:
        image += 150 * _aperture_noise() * _moffat(image.shape, x, y)
    sources = [{"x_centroid": x, "y_centroid": y, "flux": 2.0} for x, y in blobs] + [
        {"x_centroid": x, "y_centroid": y, "flux": 1.0} for x, y in stars
    ]
    # A tolerance no width can reach keeps the first width, from the blobs.
    parameter = point_source_module.POINT_SOURCE_STAR_WIDTH_INFLATION_TOLERANCE
    monkeypatch.setattr(
        point_source_module,
        "POINT_SOURCE_STAR_WIDTH_INFLATION_TOLERANCE",
        parameter.model_copy(update={"default": 100.0}),
    )
    first = measure_star_width(image, sources, 3.0 * 1.7 / 1.7)
    monkeypatch.setattr(point_source_module, "POINT_SOURCE_STAR_WIDTH_INFLATION_TOLERANCE", parameter)

    width = measure_star_width(image, sources, 3.0 * 1.7 / 1.7)

    assert first is not None and width is not None
    assert first > 1.1 * width
    assert abs(width - FWHM) < 0.5


def test_a_block_that_does_not_finish_in_time_is_left_untested_and_the_workers_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blocks not done within the limit give None; workers stop."""
    stopped: list[str] = []

    class StuckExecutor(_InProcessExecutor):
        """A pool whose first task finishes and whose others never do."""

        def submit(self, function: Callable[..., object], *arguments: object) -> Future:
            """Finish the first task; leave the others waiting.

            Returns
            -------
            future : `concurrent.futures.Future`
                Done for the first task, not done for the rest.
            """
            if type(self).mapped == 0:
                type(self).mapped += 1
                future: Future = Future()
                future.set_result(function(*arguments))
                return future
            type(self).mapped += 1
            return Future()

        def terminate_workers(self) -> None:
            """Note that the processes were stopped."""
            stopped.append("terminate")

    StuckExecutor.mapped = 0
    monkeypatch.setattr(point_source_module, "ProcessPoolExecutor", StuckExecutor)
    parameter = point_source_module.POINT_SOURCE_BLOCK_TIME_LIMIT
    monkeypatch.setattr(
        point_source_module, "POINT_SOURCE_BLOCK_TIME_LIMIT", parameter.model_copy(update={"default": 0.05})
    )
    pool = point_source_module._WorkerPool(2)

    results = pool.map(lambda value: value * 2, [1, 2, 3])

    assert results == [2, None, None]
    assert stopped == ["terminate"]
    assert pool.timed_out_blocks == 2
    assert pool._executor is None


def test_a_cancelled_wait_stops_the_workers(monkeypatch: pytest.MonkeyPatch) -> None:
    """An error while waiting (a cancelled job) stops the worker processes."""
    stopped: list[str] = []

    class CancelledExecutor(_InProcessExecutor):
        """A pool whose tasks never finish, and that notes a stop."""

        def submit(self, function: Callable[..., object], *arguments: object) -> Future:
            """Give a task that never finishes.

            Returns
            -------
            future : `concurrent.futures.Future`
                Never done.
            """
            return Future()

        def terminate_workers(self) -> None:
            """Note that the processes were stopped."""
            stopped.append("terminate")

    def cancel(*args: object, **kwargs: object) -> None:
        """Fail the way a cancelled job does.

        Raises
        ------
        KeyboardInterrupt
            Always.
        """
        raise KeyboardInterrupt

    monkeypatch.setattr(point_source_module, "ProcessPoolExecutor", CancelledExecutor)
    monkeypatch.setattr(point_source_module, "wait", cancel)
    pool = point_source_module._WorkerPool(2)

    with pytest.raises(KeyboardInterrupt):
        pool.map(lambda value: value, [1, 2])

    assert stopped == ["terminate"]


def test_the_time_limit_and_the_prepass_are_declared_values() -> None:
    """The limit, the width tolerance and the pre-pass are tuned parameters."""
    limit = point_source_module.POINT_SOURCE_BLOCK_TIME_LIMIT
    assert limit.status == EvidenceStatus.DESIGN_ESTIMATE
    for parameter in (
        point_source_module.POINT_SOURCE_PREPASS_MINIMUM_SIGNAL_TO_NOISE,
        point_source_module.POINT_SOURCE_PREPASS_CONCENTRATION_SIGMA,
        point_source_module.POINT_SOURCE_PREPASS_PROBABILITY,
        point_source_module.POINT_SOURCE_STAR_WIDTH_INFLATION_TOLERANCE,
    ):
        assert parameter.status == EvidenceStatus.MEASURED and parameter.measured_on
    settings = point_source_module.point_source_settings()
    assert settings[limit.name] == limit.default
    assert not hasattr(point_source_module, "POINT_SOURCE_MAXIMUM_GROUP_SIZE")


def _clean_positions() -> tuple[np.ndarray, np.ndarray]:
    """Give the shared scene's image and the positions of some clean stars.

    Returns
    -------
    image, positions : `numpy.ndarray`
        The image, and zero-based (x, y) of its first 12 clean stars.
    """
    image, truth = _shared_scene(13)
    clean = [item for item in truth if item["kind"] == "clean"][:12]
    return image, point_source_module._positions(_sources(clean))


def test_a_cancelled_run_stops_the_shape_build_and_the_fits() -> None:
    """Both raise at the next star once the bound run is given up on."""
    image, positions = _clean_positions()
    shape = point_source_module._build_epsf_from(image, positions, 25, 4, 2)
    run = RunAbandonment()
    run.abandon()

    with bind_abandonment(run):
        with pytest.raises(RunAbandonedError):
            point_source_module._build_epsf_from(image, positions, 25, 4, 2)
        with pytest.raises(RunAbandonedError):
            point_source_module._fit(image, shape, positions, FWHM, 1.0, point_source_module._WorkerPool(1))


def test_a_cancel_stops_the_builder_between_its_rounds(monkeypatch: pytest.MonkeyPatch) -> None:
    """The check before each round is reached, without any fit."""
    image, positions = _clean_positions()
    rounds: list[int] = []
    run = RunAbandonment()
    original = EPSFBuilder._build_epsf_step

    def give_up_after_one(self: EPSFBuilder, *args: object, **kwargs: object) -> object:
        """Count the round and then give up on the run.

        Returns
        -------
        epsf : `photutils.psf.ImagePSF`
            The shape after the round.
        """
        rounds.append(1)
        run.abandon()
        return original(self, *args, **kwargs)

    monkeypatch.setattr(EPSFBuilder, "_build_epsf_step", give_up_after_one)
    monkeypatch.setattr(point_source_module, "_StoppableFitter", point_source_module.TRFLSQFitter)

    with bind_abandonment(run), pytest.raises(RunAbandonedError):
        point_source_module._build_epsf_from(image, positions, 25, 4, 3)

    assert rounds == [1]


def test_a_cancel_stops_the_synthetic_disks() -> None:
    """The disks are not made for a run that was given up on."""
    image, positions = _clean_positions()
    shape = point_source_module._build_epsf_from(image, positions, 25, 4, 2)
    run = RunAbandonment()
    run.abandon()

    with bind_abandonment(run), pytest.raises(RunAbandonedError):
        point_source_module._disk_table(
            shape, 1.0, FWHM, np.random.default_rng(1), point_source_module._WorkerPool(1)
        )


def test_the_stoppable_fitter_builds_the_shape_of_the_default_fitter() -> None:
    """Without a cancel the shape is the one photutils builds by itself."""
    image, positions = _clean_positions()
    stars = extract_stars(NDData(image), Table({"x": positions[:, 0], "y": positions[:, 1]}), size=25)
    expected = EPSFBuilder(oversampling=4, maxiters=3, progress_bar=False)(stars).epsf

    with bind_abandonment(RunAbandonment()):
        built = point_source_module._build_epsf_from(image, positions, 25, 4, 3)

    assert np.array_equal(built.data, expected.data)


def test_a_cancel_ends_the_wait_for_busy_workers(monkeypatch: pytest.MonkeyPatch) -> None:
    """A cancel given while every worker is busy stops the workers."""
    stopped: list[str] = []

    class BusyExecutor(_InProcessExecutor):
        """A pool whose tasks never finish, and that notes a stop."""

        def submit(self, function: Callable[..., object], *arguments: object) -> Future:
            """Give a task that never finishes.

            Returns
            -------
            future : `concurrent.futures.Future`
                Never done.
            """
            return Future()

        def terminate_workers(self) -> None:
            """Note that the processes were stopped."""
            stopped.append("terminate")

    monkeypatch.setattr(point_source_module, "ProcessPoolExecutor", BusyExecutor)
    run = RunAbandonment()
    threading.Timer(0.1, run.abandon).start()

    with bind_abandonment(run), pytest.raises(RunAbandonedError):
        point_source_module._WorkerPool(2).map(abs, [1, 2])

    assert stopped == ["terminate"]


def _refuse_the_test(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make any use of the point-source test fail the test that calls this."""

    def refuse(*_args: object, **_keywords: object) -> None:
        """Fail: a spectrum image must not be tested.

        Raises
        ------
        AssertionError
            Always.
        """
        raise AssertionError("a spectrum image was tested for point sources")

    monkeypatch.setattr(star_detection_module, "_drop_extended_sources", refuse)


@pytest.mark.parametrize("find_viewing_stars", [False, True])
def test_the_run_keeps_every_detection_of_a_spectrum_image(
    stack: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, find_viewing_stars: bool
) -> None:
    """The header's grating turns the test off for both star lists."""
    path = tmp_path / "Scene_SPEC_Stacked.fits"
    _write_stack(path, _shared_scene(13)[0], frame_filter="Spectroscopy")
    _, expected = find_unique_stars(SourceDetector(), stack["raw"], test_point_sources=False)
    _refuse_the_test(monkeypatch)
    identifier = StarIdentifier()
    identifier.find_viewing_stars = find_viewing_stars

    identifier.find_stars_in_image(str(path))

    found = identifier.detected_unique_sources
    assert len(found) == len(expected)
    assert all("point_source" not in source for source in found)
    assert identifier.extended_detections_dropped_count == 0
    assert identifier.point_source_warnings == []
    if find_viewing_stars:
        assert identifier.viewing_stars.report is None
    identifier.use_image_header(fits.Header({"FILTER": "Luminance"}))
    assert not identifier.image_is_spectral


def test_the_viewer_searches_do_not_test_a_spectrum_image(
    tmp_path: Path, private_cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The viewer's saved list and star search keep every detection."""
    path = tmp_path / "Scene_SPEC_Stacked.fits"
    _write_stack(path, _shared_scene(13)[0], frame_filter="Spectroscopy")
    _refuse_the_test(monkeypatch)

    saved = measure_detections_in_file(str(path))
    searched = find_image_stars(str(path), isolation_px=1.0)

    assert saved.stars and searched.stars
    assert all(star.point_source is None for star in [*saved.stars, *searched.stars])
    assert read_dropped_detections(str(path)) == []
