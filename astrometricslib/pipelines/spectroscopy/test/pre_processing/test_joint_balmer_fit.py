"""Purpose: Tests for the joint fit of the hydrogen lines in the zero point.

Description: A faint spectrum may show each hydrogen (Balmer) line too weakly
to pass the significance test alone, yet all of them together fix one shared
wavelength shift. These tests build synthetic spectra on the camera's real
wavelength grid (3800 to 10000 A, 11.07 A per sample) with a wide blur, with
dips at the known rest wavelengths plus a known shift. They check that:

* a faint A-star spectrum, where no line reaches the single-line limit, still
  gives the shift;
* a noise bump near H-beta does not give a large offset;
* a cool star, whose hydrogen is weak, is measured from its metal lines;
* noise alone gives nothing;
* the lines that contributed are listed, and a spectrum that stops short of
  a line does not list it;
* a Be star, whose hydrogen lines are bright peaks, gives its shift from
  them, and noise or an ordinary A star gives no peak shift.
"""

import math

import numpy as np
import pytest

from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    FWHM_PER_SIGMA,
    ResolutionProfile,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.wavelength_zero_point import (
    ZERO_POINT_LINES,
    fit_balmer_lines,
    measure_line,
    measure_wavelength_zero_point,
)

# A wide blur, the camera's stored one until 2027-01-01. Faint dips then
# cover enough samples for the joint fit to work on. These tests are of the
# fit, not of the camera.
PROFILE = ResolutionProfile(
    np.array([4200.0, 4400.0, 4861.0, 5175.0, 5893.0, 6563.0, 9000.0]),
    np.array([42.0, 45.0, 102.0, 110.0, 130.0, 148.0, 148.0]),
)
WAVELENGTHS = np.arange(3800.0, 10000.0, 11.07)
LINES = {line.name: line for line in ZERO_POINT_LINES}
BALMER_NAMES = {line.name for line in ZERO_POINT_LINES if line.is_balmer}
# The blur to use where the line-spread profile gives none.
BLUR_ANGSTROM = 45.0
SHIFT_ANGSTROM = 12.0
FAINT_A_STAR = {"H-delta": 0.10, "H-gamma": 0.12, "H-beta": 0.12, "H-alpha": 0.10}
# Noise seeds for which the faint A-star spectrum below is accepted. Each
# is a fixed, repeatable spectrum.
FAINT_SEEDS = [2, 5, 8, 12, 15, 17]


def synthetic_spectrum(
    shift_angstrom: float,
    depths: dict[str, float],
    noise: float,
    seed: int,
    bumps: tuple[tuple[float, float, float], ...] = (),
    blur_angstrom: float | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Build a spectrum with Gaussian dips and white noise.

    Parameters
    ----------
    shift_angstrom : `float`
        How much too high every line reads, in Angstroms.
    depths : `dict` [`str`, `float`]
        The depth (fraction of the continuum) of each named line. A negative
        depth is a bright peak (emission).
    noise : `float`
        The noise of each sample as a fraction of the continuum.
    seed : `int`
        The noise seed.
    bumps : `tuple` [`tuple` [`float`, `float`, `float`], ...], optional
        Extra dips as (centre, depth, sigma) in Angstroms.
    blur_angstrom : `float`, optional
        The width (FWHM) of every line, in Angstroms. The camera's stored
        profile is used when it is not given.

    Returns
    -------
    wavelengths : `numpy.ndarray`
        The wavelengths, in Angstroms.
    intensity : `numpy.ndarray`
        The brightness at each wavelength.
    """
    rng = np.random.default_rng(seed)
    scaled = (WAVELENGTHS - 6900.0) / 3100.0
    continuum = 1000.0 * (1.0 + 0.3 * scaled - 0.4 * scaled**2)
    dip = np.zeros_like(WAVELENGTHS)
    for name, depth in depths.items():
        line = LINES[name]
        spread = (
            float(PROFILE.at(np.array([line.rest_wavelength_angstrom]))[0])
            if blur_angstrom is None
            else blur_angstrom
        )
        sigma = math.hypot(spread, line.intrinsic_fwhm_angstrom) / FWHM_PER_SIGMA
        centre = line.rest_wavelength_angstrom + shift_angstrom
        dip += depth * np.exp(-0.5 * ((WAVELENGTHS - centre) / sigma) ** 2)
    for centre, depth, sigma in bumps:
        dip += depth * np.exp(-0.5 * ((WAVELENGTHS - centre) / sigma) ** 2)
    return WAVELENGTHS, continuum * (1.0 - dip) * (1.0 + noise * rng.normal(size=WAVELENGTHS.size))


def single_line_offset(wavelengths: np.ndarray, intensity: np.ndarray, name: str) -> float | None:
    """Measure one line alone, as the single-line search does.

    Returns
    -------
    offset : `float` or `None`
        The line's offset in Angstroms, or `None` when it is not significant.
    """
    line = LINES[name]
    spread = float(PROFILE.at(np.array([line.rest_wavelength_angstrom]))[0])
    measured = measure_line(wavelengths, intensity, line, spread)
    return None if measured is None else measured.offset_angstrom


@pytest.mark.parametrize("seed", FAINT_SEEDS)
def test_a_faint_a_star_gives_the_shift_though_no_line_passes_alone(seed: int) -> None:
    """Four lines, each below 6 noise widths alone, give the shared shift."""
    wavelengths, intensity = synthetic_spectrum(SHIFT_ANGSTROM, FAINT_A_STAR, 0.07, seed)

    alone = [single_line_offset(wavelengths, intensity, name) for name in FAINT_A_STAR]
    record = measure_wavelength_zero_point(wavelengths, intensity, BLUR_ANGSTROM, PROFILE)

    assert all(offset is None for offset in alone)
    # The joint fit is one measurement. The faint spectrum is too noisy for
    # the template shift fit to be well measured, so nothing is applied.
    assert record.is_applied is False
    assert record.method == "lines"
    assert record.independent_line_count == 1
    assert record.line_count >= 2
    assert {line.name for line in record.lines} <= BALMER_NAMES
    assert record.offset_angstrom == pytest.approx(SHIFT_ANGSTROM, abs=3.0 * record.uncertainty_angstrom)
    assert all(line.offset_angstrom == pytest.approx(record.offset_angstrom) for line in record.lines)


@pytest.mark.parametrize("seed", [0, 3, 6])
def test_a_noise_bump_near_h_beta_no_longer_gives_a_big_offset(seed: int) -> None:
    """A deep dip 85 A from H-beta pulled H-beta by 60 A or more before.

    The faint real lines sit at a 5 A shift. The single-line search is drawn
    to the bump. The joint fit leaves H-beta out when its best dip is far
    from where the other lines point, so the record is either empty or near
    the true shift, never the bump's.
    """
    depths = {"H-delta": 0.09, "H-gamma": 0.11, "H-beta": 0.11, "H-alpha": 0.09}
    bump = (4861.3 + 85.0, 0.28, 43.0)
    wavelengths, intensity = synthetic_spectrum(5.0, depths, 0.055, seed, (bump,))

    bumped = single_line_offset(wavelengths, intensity, "H-beta")
    record = measure_wavelength_zero_point(wavelengths, intensity, BLUR_ANGSTROM, PROFILE)

    assert bumped is not None
    assert bumped > 50.0
    assert record.offset_angstrom is None or abs(record.offset_angstrom - 5.0) < 20.0


@pytest.mark.parametrize("seed", [2, 5])
def test_the_joint_fit_ignores_the_bump_and_keeps_the_true_shift(seed: int) -> None:
    """Where the other lines are strong enough, the true shift is recovered."""
    depths = {"H-delta": 0.09, "H-gamma": 0.11, "H-beta": 0.11, "H-alpha": 0.09}
    bump = (4861.3 + 85.0, 0.28, 43.0)
    wavelengths, intensity = synthetic_spectrum(5.0, depths, 0.055, seed, (bump,))

    record = measure_wavelength_zero_point(wavelengths, intensity, BLUR_ANGSTROM, PROFILE)

    assert record.is_applied is False
    assert record.independent_line_count == 1
    assert "H-beta" not in {line.name for line in record.lines}
    assert record.offset_angstrom == pytest.approx(5.0, abs=3.0 * record.uncertainty_angstrom)


@pytest.mark.parametrize("seed", range(4))
def test_a_cool_star_is_measured_from_its_metal_lines(seed: int) -> None:
    """Weak hydrogen adds nothing; Mg b and Na D carry the shift."""
    depths = {"Mg b": 0.22, "Na D": 0.22, "H-beta": 0.015, "H-alpha": 0.015}
    wavelengths, intensity = synthetic_spectrum(-15.0, depths, 0.02, seed)

    record = measure_wavelength_zero_point(wavelengths, intensity, BLUR_ANGSTROM, PROFILE)

    assert record.is_applied is True
    assert {line.name for line in record.lines} == {"Mg b", "Na D"}
    assert record.offset_angstrom == pytest.approx(-15.0, abs=6.0)


def test_noise_alone_gives_no_hydrogen_shift() -> None:
    """One hundred noise-only spectra give no joint shift and no record."""
    for seed in range(100):
        wavelengths, intensity = synthetic_spectrum(0.0, {}, 0.03, seed)
        balmer = [
            (line, float(PROFILE.at(np.array([line.rest_wavelength_angstrom]))[0]))
            for line in ZERO_POINT_LINES
            if line.is_balmer
        ]

        assert fit_balmer_lines(wavelengths, intensity, balmer) is None
        assert measure_wavelength_zero_point(wavelengths, intensity, BLUR_ANGSTROM, PROFILE).line_count == 0


def test_one_strong_line_alone_is_not_a_joint_shift() -> None:
    """Leaving out the strongest line leaves nothing, so the fit is refused."""
    wavelengths, intensity = synthetic_spectrum(0.0, {"H-beta": 0.3}, 0.02, 0)
    balmer = [
        (line, float(PROFILE.at(np.array([line.rest_wavelength_angstrom]))[0]))
        for line in ZERO_POINT_LINES
        if line.is_balmer
    ]

    assert single_line_offset(wavelengths, intensity, "H-beta") is not None
    assert fit_balmer_lines(wavelengths, intensity, balmer) is None


def test_the_lines_that_contributed_are_listed_and_h_delta_is_used() -> None:
    """A clear A star lists all four lines; H-delta is one of them."""
    depths = {"H-delta": 0.2, "H-gamma": 0.25, "H-beta": 0.3, "H-alpha": 0.25}
    wavelengths, intensity = synthetic_spectrum(8.0, depths, 0.01, 0)

    record = measure_wavelength_zero_point(wavelengths, intensity, BLUR_ANGSTROM, PROFILE)

    assert [line.name for line in record.lines] == ["H-delta", "H-gamma", "H-beta", "H-alpha"]
    # Four lines, one measurement: they share one offset.
    assert record.independent_line_count == 1
    assert record.offset_angstrom == pytest.approx(8.0, abs=2.0)


def test_a_spectrum_that_starts_after_a_line_does_not_list_it() -> None:
    """Cut at 4600 A, the spectrum cannot fit H-delta or H-gamma."""
    depths = {"H-delta": 0.2, "H-gamma": 0.25, "H-beta": 0.3, "H-alpha": 0.25}
    wavelengths, intensity = synthetic_spectrum(8.0, depths, 0.01, 0)
    keep = wavelengths >= 4600.0

    record = measure_wavelength_zero_point(wavelengths[keep], intensity[keep], BLUR_ANGSTROM, PROFILE)

    assert {line.name for line in record.lines} <= {"H-beta", "H-alpha"}
    assert "H-delta" not in {line.name for line in record.lines}


# ----------------------------------------------------- emission (a Be star)

# A Be star such as gamma Cassiopeiae: H-alpha is a tall peak, H-beta and
# H-gamma are lower ones, all at the blur this run measured (30 A).
BE_STAR = {"H-gamma": -0.04, "H-beta": -0.10, "H-alpha": -0.40}
MEASURED_BLUR = ResolutionProfile(np.array([3800.0, 10000.0]), np.array([30.0, 30.0]))


@pytest.mark.parametrize("seed", range(4))
def test_a_be_star_gives_its_shift_from_the_emission_peaks(seed: int) -> None:
    """Two or more hydrogen peaks measure the shift, as dips do."""
    wavelengths, intensity = synthetic_spectrum(-21.0, BE_STAR, 0.012, seed, blur_angstrom=30.0)

    record = measure_wavelength_zero_point(wavelengths, intensity, 30.0, MEASURED_BLUR)

    assert record.line_count >= 2
    assert {line.name for line in record.lines} <= BALMER_NAMES
    assert all(line.depth < 0.0 for line in record.lines)
    # The absorption-line references do not model emission, so the template
    # offset is not used. The peaks are one independent measurement, which is
    # recorded and not applied.
    assert record.method == "lines"
    assert record.template_is_well_measured is False
    assert record.reason is not None
    assert "emission" in record.reason
    assert record.is_applied is False
    assert record.offset_angstrom == record.line_offset_angstrom
    assert record.offset_angstrom == pytest.approx(-21.0, abs=max(3.0 * record.uncertainty_angstrom, 3.0))


def test_one_emission_peak_alone_is_not_a_shift() -> None:
    """One peak alone is no line measurement, as one dip is none.

    No line entry is recorded, so no line sets the offset.
    """
    wavelengths, intensity = synthetic_spectrum(-21.0, {"H-alpha": -0.40}, 0.012, 0, blur_angstrom=30.0)

    record = measure_wavelength_zero_point(wavelengths, intensity, 30.0, MEASURED_BLUR)

    assert record.lines == []
    assert record.independent_line_count == 0
    assert record.method != "lines"


@pytest.mark.parametrize("noise", [0.01, 0.003])
def test_an_ordinary_a_star_still_gives_dips_not_peaks(noise: float) -> None:
    """The dips win on a spectrum of absorption lines, faint or bright.

    The brighter spectrum (a third of the noise) must be applied too: the
    template fit's explained fraction does not fall as the signal-to-noise
    ratio rises.
    """
    depths = {"H-delta": 0.2, "H-gamma": 0.25, "H-beta": 0.3, "H-alpha": 0.25}
    wavelengths, intensity = synthetic_spectrum(8.0, depths, noise, 0, blur_angstrom=30.0)

    record = measure_wavelength_zero_point(wavelengths, intensity, 30.0, MEASURED_BLUR)

    assert record.is_applied is True
    assert all(line.depth > 0.0 for line in record.lines)
    assert record.offset_angstrom == pytest.approx(8.0, abs=2.0)


def test_noise_alone_gives_no_emission_shift() -> None:
    """One hundred noise-only spectra give no joint shift of peaks."""
    balmer = [(line, 30.0) for line in ZERO_POINT_LINES if line.is_balmer]
    for seed in range(100):
        wavelengths, intensity = synthetic_spectrum(0.0, {}, 0.03, seed)

        assert fit_balmer_lines(wavelengths, intensity, balmer, emission=True) is None
