"""Purpose: Verify the C cross-section fitter matches an astropy reference fit.

Description: `fit_cross_section_gaussian` in spectrum_extractor.py uses the
compiled C extension (`_extractor_c.fit_cross_section_gaussian_c`). This
module holds a slow reference fit written with astropy's `LevMarLSQFitter`
(the helper `_reference_fit_cross_section_gaussian`, used only by tests).
The two are meant to be numerically interchangeable -- the C path exists
only because it is ~325x faster at this observatory's real per-frame call
volume (see spectrum_extractor.py), not because it fits a different model.
This module fits the same synthetic cross sections both ways and checks
they agree, on realistic random inputs and on the edge cases (non-finite
pixels, unusual dtypes, large search radii, degenerate input) that a
synthetic-only happy-path comparison would miss.

Skipped when the compiled `_extractor_c` module was not built for this
interpreter (see build/linux/setup_venv.sh or
build/packaging/build_extractor_c.py). Set
ASTROMETRICS_REQUIRE_C_EXTENSION=1 to turn a missing module into a
failure instead of a skip; the Linux and Windows CI jobs set this so a
broken compile shows up as a red build rather than a vanished test.
"""

import os
import warnings

import numpy as np
import pytest
from astropy.modeling import fitting, models

from astrometricslib.exceptions import InvalidArgumentError
from astrometricslib.foundation.parameters import resolve
from astrometricslib.pipelines.spectroscopy.pre_processing import spectrum_extractor as se
from astrometricslib.utilities.exceptions import DATA_ERRORS

_REQUIRE_C_EXTENSION = os.environ.get("ASTROMETRICS_REQUIRE_C_EXTENSION") == "1"

if not se.HAS_C_EXTENSION and _REQUIRE_C_EXTENSION:
    pytest.fail(
        "ASTROMETRICS_REQUIRE_C_EXTENSION=1 but the compiled _extractor_c "
        "module is not importable -- the C build must have failed silently.",
        pytrace=False,
    )

pytestmark = pytest.mark.skipif(
    not se.HAS_C_EXTENSION,
    reason="the compiled _extractor_c module was not built; see build/packaging/build_extractor_c.py.",
)

# How far the two fitted (center_offset, sigma) pairs are allowed to
# differ. Both paths fit the same non-linear least-squares problem with
# different solvers (a hand-rolled Levenberg-Marquardt in C vs astropy's
# LevMarLSQFitter), so exact bitwise equality isn't expected -- only
# convergence to the same optimum. 1e-3 px is three orders of magnitude
# tighter than anything that could affect a downstream wavelength
# calibration or trace centerline fit.
_AGREEMENT_TOLERANCE = 1e-3


def _reference_fit_cross_section_gaussian(
    data: np.ndarray,
    center: tuple[float, float],
    perpendicular_vector: tuple[float, float],
    search_radius: float,
) -> tuple[float, float] | None:
    """Fit the cross section with astropy, as the reference for the C fit.

    Test-only. It follows the same steps as the C fit: sample pixels
    across the trail, subtract an edge background, then fit a Gaussian.

    Parameters
    ----------
    data : `numpy.ndarray`
        The picture data.
    center : `tuple[float, float]`
        Where we think the center is `(x, y)`.
    perpendicular_vector : `tuple[float, float]`
        An arrow pointing exactly sideways across the spectrum.
    search_radius : `float`
        How many pixels sideways to look.

    Returns
    -------
    fit_result : `tuple[float, float]` or `None`
        The center offset and the sigma, or None when there is no clear line.
    """
    height, width = data.shape
    perpendicular_x, perpendicular_y = perpendicular_vector
    center_x, center_y = center

    offsets = np.arange(-int(search_radius), int(search_radius) + 1)
    pixel_x = np.rint(center_x + offsets * perpendicular_x).astype(int)
    pixel_y = np.rint(center_y + offsets * perpendicular_y).astype(int)

    valid_mask = (pixel_x >= 0) & (pixel_x < width) & (pixel_y >= 0) & (pixel_y < height)
    if np.count_nonzero(valid_mask) < se._MINIMUM_CROSS_SECTION_SAMPLES.default:
        return None

    offsets_array = offsets[valid_mask].astype(float)
    values_array = data[pixel_y[valid_mask], pixel_x[valid_mask]].astype(float)

    edge_sample_count = min(2, len(values_array) // 2)
    background = float(
        np.median(np.concatenate([values_array[:edge_sample_count], values_array[-edge_sample_count:]]))
    )
    background_subtracted = values_array - background

    amplitude_guess = float(np.max(background_subtracted))
    if amplitude_guess <= 0:
        return None
    mean_guess = float(offsets_array[np.argmax(background_subtracted)])

    gaussian_model = models.Gaussian1D(amplitude=amplitude_guess, mean=mean_guess, stddev=search_radius / 3.0)
    fitter = fitting.LevMarLSQFitter()

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            fitted_model = fitter(gaussian_model, offsets_array, background_subtracted)
    except (RuntimeError, *DATA_ERRORS):
        # RuntimeError covers astropy's NonFiniteValueError (NaN in the data).
        return None

    center_offset = float(fitted_model.mean.value)
    sigma = float(fitted_model.stddev.value)

    if not np.isfinite(center_offset) or not np.isfinite(sigma):
        return None
    if sigma < resolve(se._MINIMUM_FIT_SIGMA_PX).value or sigma > search_radius * 2:
        return None
    if abs(center_offset) > search_radius:
        return None

    return center_offset, sigma


def _make_cross_section_image(
    size: int, center: float, sigma: float, amplitude: float, background: float
) -> np.ndarray:
    """Build a square image whose every row is the same 1-D Gaussian profile.

    Every row is identical, so a horizontal cross section starting at any
    row gives the same fit -- this isolates the cross-section math from
    everything else `fit_cross_section_gaussian` also has to handle
    (2-D positioning, the perpendicular vector).

    Returns
    -------
    image : `numpy.ndarray`
        A `(size, size)` float64 array with a Gaussian ridge running
        down every row.
    """
    columns = np.arange(size)[np.newaxis, :]
    profile = background + amplitude * np.exp(-0.5 * ((columns - center) / sigma) ** 2)
    return np.ascontiguousarray(np.broadcast_to(profile, (size, size)).astype(np.float64))


def _assert_fits_agree(c_result, python_result) -> None:  # ruff: ignore[missing-type-function-argument]
    """Assert two (center_offset, sigma) fit results agree within tolerance.

    Treats "both None" as agreement (both paths declined to fit) and
    fails loudly if only one side returned a fit.
    """
    if c_result is None or python_result is None:
        assert c_result is None and python_result is None, (
            f"Only one path returned a fit: C={c_result}, Python={python_result}"
        )
        return

    c_offset, c_sigma = c_result
    python_offset, python_sigma = python_result
    assert abs(c_offset - python_offset) < _AGREEMENT_TOLERANCE, (
        f"center_offset disagreement: C={c_offset}, Python={python_offset}"
    )
    assert abs(c_sigma - python_sigma) < _AGREEMENT_TOLERANCE, (
        f"sigma disagreement: C={c_sigma}, Python={python_sigma}"
    )


def test_extractor_c_matches_python_on_randomized_realistic_cross_sections() -> None:
    """Verify the C and Python fits agree across randomized realistic inputs.

    Sweeps search radius, sigma, amplitude, background, sub-pixel offset,
    and additive noise -- the dimensions that vary between real spectral
    cross sections -- through both fitting paths on the same data and
    checks every one of them agrees.

    The ranges below are deliberately kept well-conditioned (peak sigma
    not far below a pixel, comfortably inside the search window, decent
    SNR). A first version of this test sampled sigma down to 0.8px and
    offsets out to the window edge with noise up to 15% of amplitude, and
    it found a real case where the two solvers -- a hand-rolled
    Levenberg-Marquardt in C, astropy's LevMarLSQFitter in Python --
    converged to different local optima on the same noisy, barely-
    resolved peak (astropy's sigma collapsed to ~1e-38, a near-delta-
    function fit; the C path's stayed near the noise floor's width).
    That is expected behavior for a nonlinear least-squares fit on an
    ill-conditioned problem, not a bug in either solver, so asserting
    agreement there would either be flaky or need a tolerance so loose
    it stopped meaning anything. This test's job is the interchangeable
    case real spectral traces actually land in, not every input the
    fitter is willing to attempt.
    """
    random_generator = np.random.default_rng(20260827)

    for _ in range(500):
        search_radius = int(random_generator.integers(5, 40))
        sigma = float(random_generator.uniform(max(1.0, search_radius * 0.08), search_radius / 3.0))
        amplitude = float(random_generator.uniform(200, 5000))
        background = float(random_generator.uniform(0, 500))
        center_offset = float(random_generator.uniform(-search_radius / 4, search_radius / 4))
        noise_amplitude = float(random_generator.uniform(0, 0.05)) * amplitude  # SNR >= 20

        size = 4 * search_radius + 61
        image = _make_cross_section_image(size, size // 2 + center_offset, sigma, amplitude, background)
        image += random_generator.normal(0, noise_amplitude, image.shape)
        center = (float(size // 2), float(size // 2))

        c_result = se.fit_cross_section_gaussian(image, center, (1.0, 0.0), float(search_radius))
        python_result = _reference_fit_cross_section_gaussian(image, center, (1.0, 0.0), float(search_radius))
        _assert_fits_agree(c_result, python_result)
        assert c_result is not None, "well-conditioned synthetic cross section unexpectedly went unfit"


def test_extractor_c_matches_python_on_flat_field() -> None:
    """Verify both paths decline to fit a cross section with no source."""
    image = np.full((121, 121), 50.0)
    center = (60.0, 60.0)

    c_result = se.fit_cross_section_gaussian(image, center, (1.0, 0.0), 10.0)
    python_result = _reference_fit_cross_section_gaussian(image, center, (1.0, 0.0), 10.0)
    _assert_fits_agree(c_result, python_result)
    assert c_result is None


def test_extractor_c_matches_python_on_absorption_dip() -> None:
    """Verify both paths decline to fit a dip (negative amplitude guess)."""
    image = np.full((121, 121), 50.0)
    image[:, 55:66] -= 30.0
    center = (60.0, 60.0)

    c_result = se.fit_cross_section_gaussian(image, center, (1.0, 0.0), 10.0)
    python_result = _reference_fit_cross_section_gaussian(image, center, (1.0, 0.0), 10.0)
    _assert_fits_agree(c_result, python_result)
    assert c_result is None


@pytest.mark.parametrize("non_finite_value", [np.nan, np.inf, -np.inf])
def test_extractor_c_matches_python_on_non_finite_pixel(non_finite_value) -> None:  # ruff: ignore[missing-type-function-argument]
    """Verify a NaN/Inf pixel in the cross section makes both paths give up.

    A non-finite sample used to make the C extension's Levenberg-Marquardt
    loop return its untouched initial guess as if it had converged, while
    the Python path correctly returned None.
    """
    image = _make_cross_section_image(121, 60.0, 3.0, 800.0, 50.0)
    image[:, 58] = non_finite_value
    center = (60.0, 60.0)

    c_result = se.fit_cross_section_gaussian(image, center, (1.0, 0.0), 10.0)
    python_result = _reference_fit_cross_section_gaussian(image, center, (1.0, 0.0), 10.0)
    _assert_fits_agree(c_result, python_result)
    assert c_result is None


@pytest.mark.parametrize(
    ("true_sigma", "should_be_accepted"),
    [
        (se._MINIMUM_FIT_SIGMA_PX.default - 0.01, False),
        (se._MINIMUM_FIT_SIGMA_PX.default, True),
        (se._MINIMUM_FIT_SIGMA_PX.default + 0.01, True),
    ],
)
def test_extractor_c_matches_python_at_minimum_sigma_floor(true_sigma, should_be_accepted) -> None:  # ruff: ignore[missing-type-function-argument]
    """Verify both paths apply the same minimum-sigma floor at its boundary.

    Randomized-noise testing first found this gap in a roundabout way: on
    a noisy, barely-resolved line, one solver's Levenberg-Marquardt
    converged to a near-delta-function fit (sigma around 1e-38 --
    narrower than a single pixel, and not a measurement of anything
    real) while the other converged to a different, also-implausible
    width. Both were "successful" fits under the old check ("sigma > 0"),
    but they disagreed with each other and with the truth. That noisy
    reproduction isn't suitable as a regression test -- which exact
    noise draw triggers it depends on how much of the random generator's
    state prior draws already consumed, not just a fixed seed -- so this
    tests the floor itself directly: a clean, noise-free peak injected
    exactly at, just above, and just below `_MINIMUM_FIT_SIGMA_PX`.
    """
    image = _make_cross_section_image(121, 60.0, true_sigma, 800.0, 50.0)
    center = (60.0, 60.0)

    c_result = se.fit_cross_section_gaussian(image, center, (1.0, 0.0), 10.0)
    python_result = _reference_fit_cross_section_gaussian(image, center, (1.0, 0.0), 10.0)
    _assert_fits_agree(c_result, python_result)
    assert (c_result is not None) == should_be_accepted
    assert (python_result is not None) == should_be_accepted


@pytest.mark.parametrize(
    "dtype", [np.float64, np.float32, np.float16, np.int64, np.int32, np.uint16, np.bool_]
)
def test_extractor_c_matches_python_across_dtypes(dtype) -> None:  # ruff: ignore[missing-type-function-argument]
    """Verify both paths agree regardless of the input array's dtype.

    fit_cross_section_gaussian always coerces to contiguous float64
    before calling the C extension, so this exercises that coercion
    rather than the extension's (now-removed) per-dtype branches.
    """
    image = _make_cross_section_image(121, 60.0, 3.0, 800.0, 50.0)
    if dtype is np.bool_:
        cast_image = image > image.mean()
    else:
        cast_image = image.astype(dtype)
    center = (60.0, 60.0)

    c_result = se.fit_cross_section_gaussian(cast_image, center, (1.0, 0.0), 10.0)
    python_result = _reference_fit_cross_section_gaussian(
        cast_image.astype(np.float64), center, (1.0, 0.0), 10.0
    )
    _assert_fits_agree(c_result, python_result)


@pytest.mark.parametrize("search_radius", [10, 60, 100, 127, 128, 160, 200])
def test_extractor_c_matches_python_at_production_search_radii(search_radius) -> None:  # ruff: ignore[missing-type-function-argument]
    """Verify agreement up to the largest radius the pipeline derives.

    pipelines/astrometry/pipeline.py caps its derived extraction_radius_px
    at 200. The C extension's fixed-size sample buffers previously
    overflowed (a stack-smashing crash) once 2 * search_radius + 1
    exceeded that buffer's length, at search_radius >= 128.
    """
    size = 4 * search_radius + 41
    image = _make_cross_section_image(size, size // 2, 3.0, 1000.0, 100.0)
    center = (float(size // 2), float(size // 2))

    c_result = se.fit_cross_section_gaussian(image, center, (1.0, 0.0), float(search_radius))
    python_result = _reference_fit_cross_section_gaussian(image, center, (1.0, 0.0), float(search_radius))
    _assert_fits_agree(c_result, python_result)
    assert c_result is not None


def test_extractor_c_matches_python_on_non_contiguous_view() -> None:
    """Verify a Fortran-ordered (non-C-contiguous) array still fits correctly.

    fit_cross_section_gaussian must copy such a view into a contiguous
    float64 buffer before handing it to the C extension, which reads
    pixels by raw buffer offset and would otherwise silently read the
    wrong values.
    """
    image = np.asfortranarray(_make_cross_section_image(121, 60.0, 3.0, 800.0, 50.0))
    center = (60.0, 60.0)

    c_result = se.fit_cross_section_gaussian(image, center, (1.0, 0.0), 10.0)
    python_result = _reference_fit_cross_section_gaussian(image, center, (1.0, 0.0), 10.0)
    _assert_fits_agree(c_result, python_result)
    assert c_result is not None


def test_extractor_c_matches_python_on_one_dimensional_input() -> None:
    """Verify a non-2D array is rejected the same way by both entry points.

    The C extension used to silently return None for this instead of
    raising, while the Python path raised inside `data.shape` unpacking
    with an unrelated-looking ValueError.
    """
    one_dimensional_image = _make_cross_section_image(121, 60.0, 3.0, 800.0, 50.0)[0]

    with pytest.raises((ValueError, InvalidArgumentError), match="2-D"):
        se.fit_cross_section_gaussian(one_dimensional_image, (60.0, 0.0), (1.0, 0.0), 10.0)


@pytest.mark.parametrize("amplitude", [1.0, 1e-2, 1e-4])
def test_extractor_c_fit_does_not_depend_on_the_data_scale(amplitude) -> None:  # ruff: ignore[missing-type-function-argument]
    """Verify the C fit leaves its starting guess on faint trails.

    Spectral stacks are scaled 0 to 1, so a faint trail has a peak of a
    few thousandths. The fit used to stop on fixed limits (a change in
    the squared error below 1e-7, a determinant below 1e-15), which a
    faint trail meets after one step, so the fit returned its starting
    guess (the highest pixel, and a width of one third of the search
    radius). The same trail at three scales must now give the same fit,
    and it must not be the starting guess.
    """
    random_generator = np.random.default_rng(236)
    size, search_radius = 81, 12.0
    true_offset, true_sigma = 0.37, 1.7
    columns = np.arange(size)[np.newaxis, :]
    profile = np.exp(-0.5 * ((columns - (size // 2 + true_offset)) / true_sigma) ** 2)
    # Noise at one twentieth of the peak, drawn once and scaled with the data.
    noise = random_generator.normal(0.0, 0.05, (size, size))
    image = np.ascontiguousarray((0.1 + profile * 1.0 + noise) * amplitude, dtype=np.float64)
    center = (float(size // 2), float(size // 2))

    c_result = se.fit_cross_section_gaussian(image, center, (1.0, 0.0), search_radius)

    assert c_result is not None
    offset, sigma = c_result
    starting_sigma = search_radius / 3.0
    assert abs(sigma - starting_sigma) > 0.5, "the fit stayed at its starting width"
    assert abs(offset - true_offset) < 0.3
    assert abs(sigma - true_sigma) < 0.4
    # The result is the same at every scale.
    unit_scale_image = np.ascontiguousarray(image / amplitude, dtype=np.float64)
    unit_offset, unit_sigma = se.fit_cross_section_gaussian(
        unit_scale_image, center, (1.0, 0.0), search_radius
    )
    assert abs(offset - unit_offset) < _AGREEMENT_TOLERANCE
    assert abs(sigma - unit_sigma) < _AGREEMENT_TOLERANCE


def test_a_column_the_c_fit_rejects_stays_rejected() -> None:
    """Verify the C fit returns None for a flat column with no trail in it.

    A second try with astropy once found a fit in under 1% of the C fit's
    rejections on M 13 and cost about half of the run time (issue #236),
    so a rejected column is left rejected.
    """
    flat_image = np.full((81, 81), 5.0)

    assert se.fit_cross_section_gaussian(flat_image, (40.0, 40.0), (1.0, 0.0), 12.0) is None
