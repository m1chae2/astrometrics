"""Purpose: Check that the gold field's frames hold the truth that was put in.

Description: The gold field's frames are only useful if what is in them is
what the truth table says. These tests draw frames without a pipeline and
read the truth back out with simple sums, and check that the noise is that of
the camera. They need no Siril and no network. Each tolerance comes from what
was put in, not from what came out.
"""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from astropy import units as u
from astropy.io import fits
from astropy.stats import sigma_clipped_stats
from astropy.table import Table

from astrometricslib.foundation.observatory_site import ObservatorySite
from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_refraction import AtmosphericConditions
from astrometricslib.pipelines.spectroscopy.pre_processing.differential_refraction import (
    correct_differential_refraction,
)
from astrometricslib.pipelines.spectroscopy.pre_processing.spectral_resolution import (
    load_line_spread_profile,
)
from astrometricslib.pipelines.spectroscopy.processing.spectral_feature_detector import (
    _feature_equivalent_width,
)
from astrometricslib.test.synthetic.detector import CameraModel, read_out, sensor_maps
from astrometricslib.test.synthetic.gold_field import (
    CAMERA_BLUR_SIGMA_A,
    GOLD,
    blur_like_camera,
    expected_electrons,
    frame_header,
    frame_time,
    frame_wcs,
    input_spectrum,
    read_gold_truth,
    star_positions,
    variable_delta_mag,
    write_gold_field,
)
from astrometricslib.test.synthetic.spectral_frame import (
    add_dispersed_trail,
    grating_offset_px,
    grating_wavelength_a,
)
from astrometricslib.test.synthetic.stellar_models import (
    BALMER_LINES_A,
    stellar_flux,
    telluric_transmission,
)

SAMPLE_FRAME = (
    Path(__file__).parents[3]
    / "documentation/notebooks/astrometrics/sample_data/M 13/M_13_Light_Luminance_019.fits"
)
# A night with no twinkling, haze or seeing changes, through optics with no
# flaws, so that a sum of pixels gives back exactly what the table says.
STILL = replace(GOLD, scintillation=False, transparency_rms=0.0, seeing_rms=0.0, calibration_flaws=False)


@pytest.fixture(scope="module")
def truth() -> Table:
    """Read the truth table once.

    Returns
    -------
    truth : `astropy.table.Table`
        The table.
    """
    return read_gold_truth()


def _star(truth: Table, role: str) -> Table:
    """Give a table of one row, the first star with a role.

    Returns
    -------
    star : `astropy.table.Table`
        One row.
    """
    return truth[np.flatnonzero(truth["role"] == role)[:1]]


def _boxes(light: np.ndarray, x: np.ndarray, y: np.ndarray) -> list[np.ndarray]:
    """Cut a box of 17 pixels on a side around each position.

    Returns
    -------
    boxes : `list` [`numpy.ndarray`]
        One box per position.
    """
    return [
        light[round(float(row)) - 8 : round(float(row)) + 9, round(float(col)) - 8 : round(float(col)) + 9]
        for col, row in zip(x, y, strict=True)
    ]


def _trail_profile(star: Table) -> tuple[np.ndarray, np.ndarray]:
    """Read one star's noise-free spectrum trail with a plain box.

    Returns
    -------
    wavelength_a : `numpy.ndarray`
        The wavelength of each row along the trail.
    electrons : `numpy.ndarray`
        The light of 17 columns around the trail in that row, without sky.
    """
    light = expected_electrons(star, "Spectroscopy", 0, setup=STILL, blemishes=False)
    x, y = star_positions(star, frame_wcs("Spectroscopy", 0, 0, STILL), frame_time("Spectroscopy", 0))
    camera = CameraModel.from_settings_template()
    sky = STILL.spectral_sky_adu_s * STILL.spectral_exposure_s * camera.gain_e_per_adu
    tilt = np.radians(STILL.trail_angle_deg)
    rows = np.arange(int(y[0] + grating_offset_px(4100.0)), int(y[0] + grating_offset_px(7500.0)))
    values = []
    for row in rows:
        center = round(float(x[0] - (row - y[0]) * np.tan(tilt)))
        values.append((light[row, center - 8 : center + 9] - sky).sum())
    return grating_wavelength_a((rows - y[0]) / np.cos(tilt)), np.array(values)


def test_the_truth_table_has_the_stars_each_check_needs(truth: Table) -> None:
    """One star of each tested kind, and only one of them varies."""
    for role in ("a_planck", "emission", "g_star", "k_star", "variable"):
        assert np.sum(truth["role"] == role) == 1, f"the table needs exactly one {role}"
    assert np.sum(truth["role"] == "a_star") >= 3, "a few A stars, so one bad trail does not decide"
    assert list(truth["role"][truth["semi_amplitude"] > 0]) == ["variable"]
    assert list(truth["role"][truth["halpha_ew"] < 0]) == ["emission"]


def test_the_line_wavelengths_are_the_air_wavelengths_of_hydrogen() -> None:
    """The Rydberg formula gives the listed Balmer wavelengths to 0.5 A."""
    assert BALMER_LINES_A["H-alpha"] == pytest.approx(6562.8, abs=0.5)
    assert BALMER_LINES_A["H-beta"] == pytest.approx(4861.3, abs=0.5)
    assert BALMER_LINES_A["H-gamma"] == pytest.approx(4340.5, abs=0.5)


def test_the_camera_blur_keeps_a_lines_equivalent_width(truth: Table) -> None:
    """Blur makes a dip wider and shallower but keeps the light it removes."""
    star = truth[np.flatnonzero(truth["role"] == "a_star")[0]]
    wavelength = np.arange(4600.0, 5120.0, 2.0)
    ratio = input_spectrum(star, wavelength) / stellar_flux(
        wavelength, float(star["temperature_k"]), hydrogen_atmosphere=True
    )
    blurred = blur_like_camera(wavelength, ratio)
    for spectrum in (ratio, blurred):
        width = np.trapezoid(1.0 - spectrum, wavelength)
        assert width == pytest.approx(float(star["hbeta_ew"]), abs=0.1)
    assert blurred.min() > ratio.min(), "blur must make the dip shallower"
    assert CAMERA_BLUR_SIGMA_A == pytest.approx(19.8, abs=0.5), "4.1 px along the trail at 11.2 A a pixel"


def test_the_model_atmosphere_is_nearer_a_real_a_star_than_the_blackbody() -> None:
    """At 8913 K the model's blue to red ratio matches a real A2 star better.

    A blackbody of that temperature is too red. Catalogs give an A2 dwarf a
    B-V color of 0.05 (Pecaut and Mamajek 2013); the atmosphere must come
    nearer to it than the blackbody does.
    """
    wavelength = np.arange(3600.0, 7400.0, 4.0)
    blue = np.exp(-0.5 * ((wavelength - 4400.0) / 400.0) ** 2) * wavelength
    visual = np.exp(-0.5 * ((wavelength - 5500.0) / 380.0) ** 2) * wavelength

    def b_minus_v(atmosphere: bool) -> float:
        """Give a rough B-V color, with Vega's flux ratio as zero.

        Returns
        -------
        color : `float`
            B-V in magnitudes.
        """
        flux = stellar_flux(wavelength, 8913.0, hydrogen_atmosphere=atmosphere)
        ratio = (np.sum(flux * blue) / blue.sum()) / (np.sum(flux * visual) / visual.sum())
        return float(-2.5 * np.log10(ratio / 1.74))

    assert b_minus_v(False) > 0.18, "the blackbody is clearly redder than a real A star"
    assert abs(b_minus_v(True) - 0.05) < 0.12, "the atmosphere is within 0.12 mag of a real A star"


def test_each_star_has_the_light_its_magnitude_gives(truth: Table) -> None:
    """A box around a star holds the photo-electrons its magnitude gives.

    The box reaches 8 star widths, so it holds all but a millionth of the
    light.
    """
    camera = CameraModel.from_settings_template()
    stars = truth[np.isin(truth["role"], ["a_planck", "a_star", "emission", "g_star", "k_star"])]
    light = expected_electrons(stars, "Luminance", 0, setup=STILL, blemishes=False)
    x, y = star_positions(stars, frame_wcs("Luminance", 0, 0, STILL), frame_time("Luminance", 0))
    sky = STILL.luminance_sky_adu_s * STILL.luminance_exposure_s * camera.gain_e_per_adu
    for star, box in zip(stars, _boxes(light, x, y), strict=True):
        counts_per_s = 10.0 ** (0.4 * (STILL.zero_point_mag - star["g_mag"]))
        expected = counts_per_s * STILL.luminance_exposure_s * camera.gain_e_per_adu
        assert (box - sky).sum() == pytest.approx(expected, rel=1e-4), star["role"]


def test_only_the_variable_star_changes_and_by_its_sine(truth: Table) -> None:
    """Frame by frame, one star follows its sine and another stays put."""
    stars = truth[np.isin(truth["role"], ["a_planck", "variable"])]
    assert list(stars["role"]) == ["a_planck", "variable"]
    camera = CameraModel.from_settings_template()
    sky = STILL.luminance_sky_adu_s * STILL.luminance_exposure_s * camera.gain_e_per_adu
    ratios, expected = [], []
    for index in (0, 3, 7, 12):
        light = expected_electrons(stars, "Luminance", index, setup=STILL, blemishes=False)
        x, y = star_positions(stars, frame_wcs("Luminance", index, 0, STILL), frame_time("Luminance", index))
        constant, variable = ((box - sky).sum() for box in _boxes(light, x, y))
        ratios.append(variable / constant)
        expected.append(10.0 ** (-0.4 * variable_delta_mag(stars[1], frame_time("Luminance", index))))
    measured = np.array(ratios) / ratios[0]
    np.testing.assert_allclose(measured, np.array(expected) / expected[0], rtol=1e-3)
    assert np.ptp(measured) > 0.25, "the change must be far above the noise of a few percent"


@pytest.mark.parametrize(("role", "line"), [("a_star", "H-beta"), ("emission", "H-alpha")])
def test_a_trail_holds_its_lines_at_their_wavelengths(truth: Table, role: str, line: str) -> None:
    """The line's light is where the grating puts it, with its full width.

    The same star is drawn with and without the line. The share of light the
    line takes away must be centered on its wavelength to 3 A (a quarter of
    a pixel) and add up to its equivalent width to 4 percent.
    """
    star = _star(truth, role)
    column = {"H-alpha": "halpha_ew", "H-beta": "hbeta_ew"}[line]
    plain = star.copy()
    plain[column] = 0.0
    wavelength, with_line = _trail_profile(star)
    _, without = _trail_profile(plain)
    center = BALMER_LINES_A[line]
    window = np.abs(wavelength - center) < 250.0
    ratio = with_line[window] / without[window]
    # Both trails hold the same total light, so away from the line the ratio
    # is not exactly 1: take its level from the window's ends.
    ratio = ratio / np.median(ratio[np.abs(wavelength[window] - center) > 200.0])
    removed = (1.0 - ratio) * np.gradient(wavelength[window])
    assert removed.sum() == pytest.approx(float(star[column][0]), rel=0.04)
    assert np.sum(removed * wavelength[window]) / removed.sum() == pytest.approx(center, abs=3.0)


def test_a_flat_spectrum_draws_equal_rows() -> None:
    """No row gets more light because more samples happen to fall in it."""
    image = np.zeros((400, 40))
    offsets = np.arange(0.0, 300.0, 0.2)
    add_dispersed_trail(image, (25.0, 40.3), offsets, np.full(offsets.size, 2.0), 2.3, 1.5, 1.0)
    rows = image[60:320].sum(axis=1)
    np.testing.assert_allclose(rows, 2.0 / (0.2 * np.cos(np.radians(2.3))), rtol=1e-6)


def test_the_pipelines_refraction_correction_undoes_the_air_in_the_frames(truth: Table) -> None:
    """One star, no noise: the frames' air and the correction must cancel.

    The frames hold the refraction Astropy computes; the pipeline corrects
    with its own formula. Uncorrected, H-gamma and H-beta land where the air
    moved them; corrected, within 0.5 A of their wavelengths. This also fixes
    the sign: a wrong one would double the shift.
    """
    star = _star(truth, "a_star")
    camera_x, camera_y = star_positions(
        star, frame_wcs("Spectroscopy", 0, 0, STILL), frame_time("Spectroscopy", 0, 0, STILL)
    )
    site = ObservatorySite(
        latitude_deg=STILL.site_latitude_deg,
        longitude_deg=STILL.site_longitude_deg,
        elevation_m=STILL.site_elevation_m,
    )
    air = AtmosphericConditions(
        pressure_hpa=STILL.pressure_hpa,
        temperature_c=STILL.temperature_c,
        relative_humidity_pct=STILL.humidity_pct,
        source="the made-up night",
    )
    wavelength, electrons = _trail_profile(star)
    corrected, record = correct_differential_refraction(
        wavelength,
        electrons,
        header=dict(frame_header("Spectroscopy", 0, 0, STILL)),
        wcs=frame_wcs("Spectroscopy", 0, 0, STILL),
        target_pixel_xy=(float(camera_x[0]), float(camera_y[0])),
        dispersion_image_angle_degrees=90.0 + STILL.trail_angle_deg,
        site=site,
        conditions=air,
        dispersion_angstrom_per_px=lambda values: np.full(np.shape(values), STILL.dispersion_a_per_px),
    )
    assert record.is_applied, record.reason
    shifts = {}
    for line, column in (("H-gamma", "hgamma_ew"), ("H-beta", "hbeta_ew")):
        plain = star.copy()
        plain[column] = 0.0
        _, without = _trail_profile(plain)
        center = BALMER_LINES_A[line]
        for name, labels in (("uncorrected", wavelength), ("corrected", corrected)):
            window = np.abs(labels - center) < 200.0
            ratio = electrons[window] / without[window]
            ratio = ratio / np.median(ratio[np.abs(labels[window] - center) > 150.0])
            removed = (1.0 - ratio) * np.gradient(labels[window])
            shifts[line, name] = float(np.sum(removed * labels[window]) / removed.sum() - center)
    assert shifts["H-gamma", "uncorrected"] > 1.0, "the air must move H-gamma clearly toward the red"
    assert shifts["H-beta", "uncorrected"] > 0.5
    assert abs(shifts["H-gamma", "corrected"]) < 0.5
    assert abs(shifts["H-beta", "corrected"]) < 0.5


# Findings: what the pipeline's own width of a line gives on noise-free input.
# The check stays as it is; a fix turns the expected failure into a failure,
# and the mark then comes off.
_WINDOW_FINDING = "finding: the window of 1.5 stored line spreads cuts the line, 12.4 A for 14.5"
_BAND_FINDING = "finding: the oxygen B band lies in the red continuum band, 27.9 A for 14.5"
_EMISSION_FINDING = "finding: the oxygen B band lies in the red continuum band, -14.6 A for -30"


@pytest.mark.parametrize(
    ("role", "line", "column"),
    [
        ("a_star", "H-beta", "hbeta_ew"),
        pytest.param(
            "a_star", "H-gamma", "hgamma_ew", marks=pytest.mark.xfail(strict=True, reason=_WINDOW_FINDING)
        ),
        pytest.param(
            "a_star", "H-alpha", "halpha_ew", marks=pytest.mark.xfail(strict=True, reason=_BAND_FINDING)
        ),
        pytest.param(
            "emission", "H-alpha", "halpha_ew", marks=pytest.mark.xfail(strict=True, reason=_EMISSION_FINDING)
        ),
    ],
)
def test_the_pipelines_width_of_a_noise_free_line(truth: Table, role: str, line: str, column: str) -> None:
    """The pipeline's width function, on the exact blurred input, gives W.

    No noise, so any difference is the method's own: 5 percent allows for the
    edges of its window and its curved continuum.
    """
    star = truth[np.flatnonzero(truth["role"] == role)[0]]
    wavelength = np.arange(3800.0, 8300.0, 1.0)
    seen = blur_like_camera(wavelength, input_spectrum(star, wavelength) * telluric_transmission(wavelength))
    samples = np.arange(3800.0, 8300.0, 11.15)
    flux = np.interp(samples, wavelength, seen)
    rest, half_window = {"H-alpha": (6563.0, 25.0), "H-beta": (4861.0, 25.0), "H-gamma": (4340.0, 20.0)}[line]
    measured = _feature_equivalent_width(
        samples,
        flux,
        np.full(samples.size, 0.01),
        rest,
        half_window,
        40.0,
        load_line_spread_profile("ZWO ASI 533MM Pro"),
    )
    assert measured.equivalent_width_angstrom == pytest.approx(float(star[column]), rel=0.05)


def test_the_same_seed_gives_the_same_frames(tmp_path: Path, truth: Table) -> None:
    """A seed fixes the noise and the pointing; another seed changes them."""
    stars = truth[truth["role"] != "field"]
    data = []
    for name, seed in (("first", 3), ("again", 3), ("other", 4)):
        paths = write_gold_field(tmp_path / name, seed, 1, 0, truth=stars)
        data.append(fits.getdata(paths["Luminance"][0], memmap=False))
    np.testing.assert_array_equal(data[0], data[1])
    assert np.mean(data[0] != data[2]) > 0.5


def test_a_frame_has_a_real_frames_header_and_names_no_site(tmp_path: Path, truth: Table) -> None:
    """The header marks the frame as made up and says nothing of a place."""
    paths = write_gold_field(tmp_path, 0, 0, 1, truth=_star(truth, "a_star"))
    header = fits.getheader(paths["Spectroscopy"][0])
    assert header["SYNTHETC"] is True
    assert (header["FILTER"], header["GAIN"], header["OFFSET"]) == ("Spectroscopy", 0.0, 10.0)
    assert not [key for key in header if key.startswith(("SITE", "LAT", "LONG", "OBSGEO", "ALT-OBS"))]
    data = fits.getdata(paths["Spectroscopy"][0], memmap=False)
    assert data.dtype == np.uint16 and data.shape == GOLD.shape
    assert not np.any(data % 4), "a 14-bit camera stores steps of 4"


def test_the_frames_are_three_minutes_apart() -> None:
    """24 Luminance frames then cover 2.4 periods of the variable star."""
    step = frame_time("Luminance", 1) - frame_time("Luminance", 0)
    assert step.to_value(u.s) == pytest.approx(180.0)


def test_the_noise_gives_back_the_gain_and_read_noise() -> None:
    """A photon transfer: variance against mean is a straight line.

    Its slope is 1 / gain and its value at no light is the read noise squared
    (in counts) plus the variance of rounding to steps of 4. This is how a
    camera's gain and read noise are measured: the difference of two frames
    at each light level, which cancels the flat field. 40,000 pixels give
    each variance to 0.7 percent.
    """
    camera = CameraModel.from_settings_template()
    rng = np.random.default_rng(11)
    sensor = sensor_maps((200, 200), replace(camera, warm_pixels=0), seed=1)
    signals, variances = [], []
    for electrons in (0.0, 30.0, 100.0, 300.0, 1000.0, 3000.0, 10000.0):
        light = np.full((200, 200), electrons)
        first, second = (read_out(light, camera, rng, 0.0, sensor).astype(float) for _ in range(2))
        signals.append((first.mean() + second.mean()) / 2.0 - camera.bias_adu)
        variances.append(np.var(first - second) / 2.0)
    slope, intercept = np.polyfit(signals, variances, 1, w=1.0 / np.array(variances))
    assert slope == pytest.approx(1.0 / camera.gain_e_per_adu, rel=0.02)
    read_noise_adu = camera.read_noise_e / camera.gain_e_per_adu
    assert intercept == pytest.approx(read_noise_adu**2 + camera.step_adu**2 / 12.0, abs=1.5)


def test_the_sky_noise_is_that_of_a_real_frame() -> None:
    """A 30 s sky drawn here is as noisy as the sky of a real M 13 frame.

    The sky level is the one the generator uses. The real frame also holds
    faint stars below the clipping, so the two may differ by 10 percent.
    """
    if not SAMPLE_FRAME.is_file() or SAMPLE_FRAME.stat().st_size < 1_000_000:
        pytest.skip("the Git LFS sample frame is not checked out")
    _, real_sky, real_noise = sigma_clipped_stats(fits.getdata(SAMPLE_FRAME, memmap=False), sigma=3.0)
    camera = CameraModel.from_settings_template()
    electrons = GOLD.luminance_sky_adu_s * 30.0 * camera.gain_e_per_adu
    drawn = read_out(np.full((1000, 1000), electrons), camera, np.random.default_rng(2), 30.0)
    _, sky, noise = sigma_clipped_stats(drawn, sigma=3.0)
    assert sky - camera.bias_adu == pytest.approx(real_sky, rel=0.02)
    assert noise == pytest.approx(real_noise, rel=0.1)
