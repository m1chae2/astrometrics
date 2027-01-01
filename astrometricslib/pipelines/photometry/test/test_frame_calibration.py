"""Purpose: Test that photometry calibrates its frames, on made-up truth.

Description: Every expected value comes from the made-up light, flat, dark and
bias, never from the program's own answer. The tests check that:

* `calibrate_pixels` follows Siril's ``calibrate`` rule (checked against
  Siril 1.4.6: the flat divided by the mean of its middle third, red and blue
  scaled to green first, negative values kept);
* one pixel's error is the variance proved in Lean (``pixelVariance``);
* a vignetted star field with bias and dark comes out with every star's
  brightness within its error, with errors the size of the real scatter, while
  the raw frames read the outer stars too faint;
* a saturated star is still flagged after calibration;
* the frames chosen are the ones ``calibration.match`` names, and what cannot
  be matched is said once, in the approved words.
"""

import logging
import math
import re
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits
from photutils.aperture import CircularAperture

from astrometricslib._internal.drivers.calibration_library import CalibrationLibrary
from astrometricslib._internal.drivers.siril.stacking import calibration_masters
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.pipelines.photometry import batch
from astrometricslib.pipelines.photometry.pre_processing import run_calibration
from astrometricslib.pipelines.photometry.pre_processing.detector_noise import DetectorNoise
from astrometricslib.pipelines.photometry.pre_processing.frame_mapping import wcs_from_solved_header
from astrometricslib.pipelines.photometry.pre_processing.frame_photometry import (
    APERTURE_RADIUS_PX,
    aperture_flux_error_adu,
)
from astrometricslib.pipelines.photometry.pre_processing.pixel_calibration import (
    FrameCalibration,
    calibrate_pixels,
    clear_calibration_cache,
)
from astrometricslib.pipelines.photometry.pre_processing.stack_frame_maps import FrameMap, FrameMaps
from astrometricslib.pipelines.photometry.pre_processing.stack_star_list import RunStarList
from astrometricslib.pipelines.photometry.run_warnings import NOTICE_RECORD_ATTRIBUTE
from astrometricslib.pipelines.stacking.calibration_catalog import match_calibration
from astrometricslib.test.synthetic import SyntheticStar, drifted_frame_solves
from astrometricslib.test.synthetic.photometry_frame import render_stars

FULL_SCALE_ADU = 65535.0
GAIN_E_PER_ADU = 0.8
READ_NOISE_E = 3.8
BIAS_ADU = 395.0
DARK_E = 4.0
SKY_E = 200.0
EXPOSURE_S = 30.0
SIZE = 300
STAR_SIGMA_PX = 1.3
FRAMES = 60
CENTER = (SIZE - 1) / 2.0
CORNER_PX = math.hypot(CENTER, CENTER)
# The share of the way to the corner of each star, along four diagonals.
RADII = (0.1, 0.5, 0.65, 0.8)


@pytest.fixture(autouse=True)
def _no_kept_masters() -> Iterator[None]:
    """Start and end each test with no master frame held in memory.

    Yields
    ------
    nothing : `None`
        The test runs here.
    """
    clear_calibration_cache()
    yield
    clear_calibration_cache()


def vignetting(corner_loss: float, shape: tuple[int, int] = (SIZE, SIZE)) -> np.ndarray:
    """Make the share of light that reaches each pixel.

    Returns
    -------
    light : `numpy.ndarray`
        1 in the middle, ``1 - corner_loss`` in the corners.
    """
    y, x = np.mgrid[0 : shape[0], 0 : shape[1]].astype(float)
    center_y, center_x = (shape[0] - 1) / 2, (shape[1] - 1) / 2
    squared = ((x - center_x) ** 2 + (y - center_y) ** 2) / (center_x**2 + center_y**2)
    return 1.0 - corner_loss * squared


def write_master(path: Path, adu: np.ndarray) -> str:
    """Write a master frame as Siril does: 32-bit floats of ADU over 65535.

    Returns
    -------
    path : `str`
        The file.
    """
    fits.PrimaryHDU((adu / FULL_SCALE_ADU).astype(np.float32)).writeto(path, overwrite=True)
    return str(path)


def middle_third(values: np.ndarray) -> np.ndarray:
    """Give the middle third of a frame, across and down.

    Returns
    -------
    middle : `numpy.ndarray`
        The cut.
    """
    height, width = values.shape
    return values[height // 3 : 2 * (height // 3), width // 3 : 2 * (width // 3)]


def test_calibration_is_dark_subtraction_over_the_flat_of_the_middle_third(tmp_path: Path) -> None:
    """Negative values stay, and a flat pixel of zero gives zero."""
    raw = np.arange(90 * 120, dtype=np.uint16).reshape(90, 120)
    dark = np.full(raw.shape, 400.0)
    dark[0, 0] = 3000.0
    flat = np.full(raw.shape, 10000.0)
    flat[30:60, 40:80] = 20000.0  # the middle third
    flat[5, 5] = 0.0
    calibration = FrameCalibration(
        dark_path=write_master(tmp_path / "dark.fits", dark),
        flat_path=write_master(tmp_path / "flat.fits", flat),
    )

    frame = calibrate_pixels(raw, calibration)

    level = flat[30:60, 40:80].mean()
    expected = np.divide((raw - dark) * level, flat, out=np.zeros(raw.shape), where=flat > 0)
    assert frame.pixels == pytest.approx(expected, abs=0.01)
    assert frame.pixels[0, 0] < 0
    assert frame.pixels[5, 5] == pytest.approx(0.0, abs=1e-12)


def test_red_and_blue_of_a_color_flat_are_scaled_to_green_first(tmp_path: Path) -> None:
    """The light keeps its color: only the shading of the flat is removed."""
    shading = vignetting(0.3, (90, 120))
    channel = np.empty(shading.shape)
    channel[0::2, 0::2], channel[0::2, 1::2] = 0.5, 1.0  # red, green
    channel[1::2, 0::2], channel[1::2, 1::2] = 1.0, 0.7  # green, blue
    light = 1000.0 * channel
    raw = BIAS_ADU + light * shading
    calibration = FrameCalibration(
        bias_path=write_master(tmp_path / "bias.fits", np.full(shading.shape, BIAS_ADU)),
        flat_path=write_master(tmp_path / "flat.fits", 20000.0 * channel * shading),
        bayer_pattern="RGGB",
    )

    frame = calibrate_pixels(raw, calibration)

    # Each pixel keeps its own color's light; the shading is gone and the
    # level is the middle third's.
    expected = light * middle_third(shading).mean()
    assert frame.pixels == pytest.approx(expected, rel=2e-3)


def test_the_dark_current_is_what_the_dark_holds_above_the_bias(tmp_path: Path) -> None:
    """Without a bias master the profile's level stands in; without both, 0."""
    dark = write_master(tmp_path / "dark.fits", np.full((30, 30), BIAS_ADU + 7.0))
    bias = write_master(tmp_path / "bias.fits", np.full((30, 30), BIAS_ADU))
    raw = np.zeros((30, 30))

    with_bias = calibrate_pixels(raw, FrameCalibration(dark_path=dark, bias_path=bias))
    with_level = calibrate_pixels(raw, FrameCalibration(dark_path=dark, bias_level_adu=BIAS_ADU + 2.0))
    with_neither = calibrate_pixels(raw, FrameCalibration(dark_path=dark))

    assert with_bias.dark_current_adu == pytest.approx(7.0, abs=0.01)
    assert with_level.dark_current_adu == pytest.approx(5.0, abs=0.01)
    assert with_neither.dark_current_adu == pytest.approx(0.0, abs=1e-12)


def test_one_pixel_without_a_sky_ring_has_the_variance_lean_proved() -> None:
    """``pixelVariance`` in the Lean files is the formula's one-pixel case."""
    lean = (
        Path(__file__).parents[3] / "test/equations/MeasurementEquations/CameraPixel/Moments.lean"
    ).read_text(encoding="utf-8")
    proved = re.search(r"def pixelVariance.*?:=\s*\n\s*(.+?)\n", lean, re.DOTALL)
    assert proved is not None
    assert proved[1] == "(electrons + readNoise * readNoise + scintillation * scintillation) / (gain * gain)"

    electrons, read_noise, gain = 5000.0, 3.8, 0.8
    noise = DetectorNoise(gain, read_noise, False, False)
    error = aperture_flux_error_adu(electrons / gain, 0.0, 1.0, 0.0, noise)

    assert error**2 == pytest.approx((electrons + read_noise**2) / gain**2)


def star_positions() -> list[tuple[float, float]]:
    """Place stars near the middle and out toward each corner.

    Returns
    -------
    positions : `list` [`tuple` [`float`, `float`]]
        Pixel positions, one for each radius along each diagonal.
    """
    positions = []
    for share in RADII:
        offset = share * CORNER_PX / math.sqrt(2.0)
        for sign_x, sign_y in ((1, 1), (-1, 1), (-1, -1), (1, -1)):
            positions.append((CENTER + sign_x * offset + 0.3, CENTER + sign_y * offset - 0.2))
    return positions


SATURATED_STAR = (CENTER + 40.0, CENTER)


def write_field(folder: Path, corner_loss: float) -> tuple[list[str], FrameCalibration, np.ndarray]:
    """Write frames of a vignetted star field and the masters for them.

    Returns
    -------
    paths : `list` [`str`]
        The light frames.
    calibration : `FrameCalibration`
        The master dark, bias and flat, made from made-up frames.
    truth : `numpy.ndarray`
        Each star's true flux in calibrated ADU per second, in the order of
        `star_positions` (the saturated star left out).
    """
    rng = np.random.default_rng(11)
    light = vignetting(corner_loss)
    stars = [SyntheticStar(x, y, 40000.0, STAR_SIGMA_PX * 2.3548) for x, y in star_positions()]
    bright = SyntheticStar(*SATURATED_STAR, 900000.0, STAR_SIGMA_PX * 2.3548)
    scene = render_stars([*stars, bright], (SIZE, SIZE)) + SKY_E

    def camera(electrons: np.ndarray) -> np.ndarray:
        """Read out electrons: read noise, gain, bias, whole numbers.

        Returns
        -------
        adu : `numpy.ndarray`
            The stored values.
        """
        read = rng.normal(0.0, READ_NOISE_E, electrons.shape)
        return np.clip(np.rint((electrons + read) / GAIN_E_PER_ADU + BIAS_ADU), 0, FULL_SCALE_ADU)

    empty = np.zeros_like(light)
    darks = [camera(rng.poisson(DARK_E + empty).astype(float)) for _ in range(30)]
    biases = [camera(empty) for _ in range(30)]
    flats = [camera(rng.poisson(30000.0 * light).astype(float)) for _ in range(30)]
    bias_master = np.mean(biases, axis=0)
    calibration = FrameCalibration(
        dark_path=write_master(folder / "dark.fits", np.median(darks, axis=0)),
        bias_path=write_master(folder / "bias.fits", bias_master),
        flat_path=write_master(folder / "flat.fits", np.mean(flats, axis=0) - bias_master),
    )

    paths = []
    for index in range(FRAMES):
        electrons = rng.poisson(scene * light).astype(float) + rng.poisson(DARK_E, light.shape)
        header = fits.Header()
        moment = datetime(2026, 9, 24, 3, 0, 0) + timedelta(seconds=40 * index)
        header["DATE-OBS"] = moment.isoformat()
        header["EXPTIME"] = EXPOSURE_S
        header["EGAIN"] = GAIN_E_PER_ADU
        header["RDNOISE"] = READ_NOISE_E
        path = folder / f"light_{index:02d}.fits"
        fits.PrimaryHDU(camera(electrons).astype(np.uint16), header).writeto(path)
        paths.append(str(path))

    # The truth: the share of a star's light the circle holds, on a clean
    # picture of the star alone, scaled as a calibrated frame is.
    radius = float(resolve(APERTURE_RADIUS_PX).value)
    level = middle_third(light).mean()
    truth = []
    for star in stars:
        alone = render_stars([star], (SIZE, SIZE))
        circle = CircularAperture((star.x, star.y), r=radius).to_mask(method="exact")
        truth.append(circle.get_values(alone).sum() / GAIN_E_PER_ADU * level / EXPOSURE_S)
    return paths, calibration, np.array(truth)


def measure_field(paths: list[str], calibration: FrameCalibration | None) -> SimpleNamespace:
    """Measure the field's stars over every frame.

    Returns
    -------
    measured : `types.SimpleNamespace`
        ``flux`` and ``error``, stars by frames, the saturated star's
        ``saturated`` flags and the analyzer.
    """
    wcs = wcs_from_solved_header(drifted_frame_solves(paths, (SIZE, SIZE), (0.0, 0.0))[paths[0]].header)
    pixels = np.array([*star_positions(), SATURATED_STAR])
    sky = np.asarray(wcs.all_pix2world(pixels, 0), dtype=float)
    count = len(pixels)
    star_list = RunStarList(
        library_ids=[f"Gaia DR3 {index}" for index in range(count)],
        names=[f"Star {index}" for index in range(count)],
        aliases=[[] for _ in range(count)],
        gaia_source_ids=[None] * count,
        g_mag=np.full(count, np.nan),
        ra_deg=sky[:, 0],
        dec_deg=sky[:, 1],
        outside_stack=np.zeros(count, dtype=bool),
        pmra_mas_per_year=np.full(count, np.nan),
        pmdec_mas_per_year=np.full(count, np.nan),
        blended=np.zeros(count, dtype=bool),
        catalog_mag=np.full(count, np.nan),
        catalog_band=[None] * count,
        b_minus_v=np.full(count, np.nan),
        ambiguous=np.zeros(count, dtype=bool),
        listed_variable=np.zeros(count, dtype=bool),
        catalog=[None] * count,
    )
    frame_maps = FrameMaps(maps={path: FrameMap(wcs, SIZE, SIZE, "composed", None) for path in paths})
    (analyzer,) = batch.measure_sessions(
        [SimpleNamespace(id="night", frame_paths=paths)],
        target=Target(id="M 99"),
        star_list=star_list,
        frame_maps=frame_maps,
        id_prefix_enabled=False,
        apertures=[(75.0, None)],
        max_workers=1,
        calibrations=None if calibration is None else dict.fromkeys(paths, calibration),
    )
    states = {state.star_id: state for state in analyzer.states}
    ordered = [states[f"Gaia DR3 {index}"] for index in range(count)]
    return SimpleNamespace(
        flux=np.array([state.curve.flux for state in ordered[:-1]]),
        error=np.array([state.curve.flux_err for state in ordered[:-1]]),
        saturated=ordered[-1].curve.saturated,
        analyzer=analyzer,
    )


@pytest.mark.parametrize("corner_loss", [0.20, 0.04], ids=["20 percent", "the real flat's size"])
def test_a_vignetted_field_comes_out_right_with_errors_of_the_right_size(
    tmp_path: Path, corner_loss: float
) -> None:
    """Each star's mean is within its error; errors match the scatter."""
    paths, calibration, truth = write_field(tmp_path, corner_loss)

    calibrated = measure_field(paths, calibration)
    raw = measure_field(paths, None)

    mean_error = np.sqrt(np.mean(calibrated.error**2, axis=1) / FRAMES)
    # 4 errors of the mean, and 0.3 percent for where the circle sits and the
    # masters' own noise.
    assert np.all(np.abs(calibrated.flux.mean(axis=1) - truth) < 4.0 * mean_error + 0.003 * truth)
    ratio = np.sqrt(np.mean(calibrated.error**2) / np.mean(np.var(calibrated.flux, axis=1, ddof=1)))
    assert 0.9 < ratio < 1.1
    # Without the flat the stars far from the middle read too faint.
    far = slice(-4, None)
    lost_mag = -2.5 * np.log10(raw.flux[far].mean(axis=1) / truth[far])
    expected_mag = -2.5 * math.log10(1.0 - corner_loss * RADII[-1] ** 2)
    assert np.all(lost_mag > 0.8 * expected_mag)


def test_a_saturated_star_stays_flagged_when_its_calibrated_pixels_fall_below_the_level(
    tmp_path: Path,
) -> None:
    """Saturation is judged on the raw pixels, which still hold the clip."""
    paths, calibration, _truth = write_field(tmp_path, 0.04)

    measured = measure_field(paths, calibration)

    assert bool(np.all(measured.saturated))
    assert measured.analyzer.flat_fielded


# A camera the shipped settings know, so no "unknown camera" warning is logged.
CAMERA = "ZWO CCD ASI533MM Pro"


def record(path: str, **capture: object) -> FrameRecord:
    """Describe a frame as the library does.

    Returns
    -------
    frame : `FrameRecord`
        A record of a 30 s Luminance frame, with `capture` put over it.
    """
    values = {
        "camera": CAMERA,
        "filter": "Luminance",
        "gain": 0,
        "offset": 10,
        "binning": 1,
        "exposure_s": 30.0,
        "sensor_temperature_c": -10.0,
        **capture,
    }
    return FrameRecord.model_validate({"path": path, "capture": values})


def camera_frame(path: Path, level: float, **cards: object) -> str:
    """Write one small raw frame with the header the camera writes.

    Returns
    -------
    path : `str`
        The file.
    """
    rng = np.random.default_rng(len(str(path)) + int(level))
    data = np.clip(rng.normal(level, 5.0, (64, 64)), 0, FULL_SCALE_ADU).astype(np.uint16)
    header = fits.Header()
    values = {
        "INSTRUME": CAMERA,
        "GAIN": 0,
        "OFFSET": 10,
        "XBINNING": 1,
        "YBINNING": 1,
        "EXPTIME": 30.0,
        "CCD-TEMP": -10.0,
        "FILTER": "Luminance",
        **cards,
    }
    for key, value in values.items():
        header[key] = value
    fits.PrimaryHDU(data, header).writeto(path)
    return str(path)


def made_up_library(
    folder: Path, *, darks: int = 3, biases: int = 3, flats: int = 3, flat_gain: int = 0
) -> CalibrationLibrary:
    """Make a calibration library of made-up frames, kept in memory only.

    Returns
    -------
    library : `CalibrationLibrary`
        The library.
    """
    library = CalibrationLibrary(app_config=get_configuration())
    library.dark_frames, library.bias_frames, library.flat_frames = {}, {}, {}
    for index in range(darks):
        library.add_dark_frame(camera_frame(folder / f"dark_{index}.fits", 400.0 + index))
    for index in range(biases):
        library.add_bias_frame(camera_frame(folder / f"bias_{index}.fits", 395.0 + index, EXPTIME=0.001))
    for index in range(flats):
        path = camera_frame(folder / f"flat_{index}.fits", 30000.0 + index, GAIN=flat_gain, EXPTIME=1.0)
        library.add_flat_frame(path, "Scope A")
    return library


@pytest.fixture
def fake_siril(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Build master frames with NumPy in Siril's format, in place of Siril.

    Returns
    -------
    scripts : `list` [`list` [`str`]]
        The commands of each script that was run.
    """
    scripts: list[list[str]] = []

    def run(directory: str, commands: list[str], *_arguments: object, **_options: object) -> bool:
        """Average the staged frames of each kind into its master.

        Returns
        -------
        succeeded : `bool`
            Always `True`.
        """
        scripts.append(commands)
        folder = Path(directory)
        for staged, name in (
            ("biases", "bias_stacked.fits"),
            ("darks", "dark_stacked.fits"),
            ("flats", "flat_stacked.fits"),
        ):
            frames = [fits.getdata(path, memmap=False) for path in sorted((folder / staged).glob("*.fits"))]
            if frames:
                write_master(folder / "process" / name, np.mean(frames, axis=0))
        return True

    monkeypatch.setattr(calibration_masters, "run_siril_script", run)
    return scripts


def said(records: list[logging.LogRecord]) -> list[str]:
    """Give the warnings a job would list.

    Returns
    -------
    sentences : `list` [`str`]
        The warning records not marked as kept to the job log.
    """
    return [
        record.getMessage()
        for record in records
        if record.levelno >= logging.WARNING and not getattr(record, NOTICE_RECORD_ATTRIBUTE, False)
    ]


def prepare(folder: Path, library: CalibrationLibrary, frames: list[FrameRecord]) -> dict:
    """Choose and build the calibration of one night's frames.

    Returns
    -------
    calibrations : `dict` [`str`, `FrameCalibration`]
        The calibration of each frame path.
    """
    session = SimpleNamespace(id="night", frame_paths=[frame.path for frame in frames])
    batches = run_calibration.choose_calibration_batches(
        [session], {frame.path: frame for frame in frames}, library
    )
    work = folder / "masters"
    work.mkdir(exist_ok=True)
    return run_calibration.prepare_run_calibration(
        batches, library=library, config=get_configuration(), folder=str(work)
    )


def lights(folder: Path, **cards: object) -> list[FrameRecord]:
    """Write two light frames and describe them.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The records.
    """
    capture = {}
    if "EXPTIME" in cards:
        capture["exposure_s"] = cards["EXPTIME"]
    return [
        record(camera_frame(folder / f"light_{index}.fits", 1000.0 + index, **cards), **capture)
        for index in range(2)
    ]


def test_the_frames_chosen_are_the_ones_calibration_match_names(tmp_path: Path) -> None:
    """Photometry and the stacker's matching answer agree file for file."""
    library = made_up_library(tmp_path)
    frames = lights(tmp_path)

    (chosen,) = run_calibration.choose_calibration_batches(
        [SimpleNamespace(id="night", frame_paths=[frame.path for frame in frames])],
        {frame.path: frame for frame in frames},
        library,
    )
    (match,) = match_calibration(library, frames)

    assert sorted(chosen.choice.dark.frames) == sorted(match.dark.files)
    assert sorted(chosen.choice.bias.frames) == sorted(match.bias.files)
    assert sorted(chosen.choice.flat.frames) == sorted(match.flat.files)


def test_matching_frames_are_calibrated_with_no_warning_and_a_cached_master_is_reused(
    tmp_path: Path, fake_siril: list[list[str]], caplog: pytest.LogCaptureFixture
) -> None:
    """A second run takes the masters from the cache without Siril."""
    library = made_up_library(tmp_path)
    frames = lights(tmp_path)

    first = prepare(tmp_path, library, frames)
    second = prepare(tmp_path / "masters", library, frames)

    assert len(fake_siril) == 1
    # Siril runs none of the commands of a script with no "requires" line.
    assert fake_siril[0][0].startswith("requires ")
    for calibrations in (first, second):
        calibration = calibrations[frames[0].path]
        assert calibration.dark_path is not None
        assert calibration.bias_path is not None
        assert calibration.flat_path is not None
    assert said(caplog.records) == []


@pytest.mark.parametrize(
    ("library_options", "cards", "sentences"),
    [
        ({"flats": 0}, {}, ["No matching flats for Luminance"]),
        ({}, {"EXPTIME": 60.0}, ["No matching dark at 60 s, bias used"]),
        ({"darks": 0, "biases": 0}, {}, ["No matching dark or bias"]),
    ],
    ids=["no flat", "no dark", "no dark or bias"],
)
def test_what_cannot_be_matched_is_said_once(
    tmp_path: Path,
    fake_siril: list[list[str]],
    caplog: pytest.LogCaptureFixture,
    library_options: dict,
    cards: dict,
    sentences: list[str],
) -> None:
    """The run measures on and says what it left out, in the approved words."""
    library = made_up_library(tmp_path, **library_options)

    prepare(tmp_path, library, lights(tmp_path, **cards))

    assert said(caplog.records) == sentences


def test_a_flat_of_another_telescope_is_not_used(
    tmp_path: Path,
    fake_siril: list[list[str]],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stacker's fallback to the first telescope's flats is refused."""
    library = made_up_library(tmp_path)
    monkeypatch.setattr(run_calibration, "frame_telescope_name", lambda *_arguments: "Scope B")
    frames = lights(tmp_path)

    calibrations = prepare(tmp_path, library, frames)

    assert calibrations[frames[0].path].flat_path is None
    assert "No matching flats for Luminance" in said(caplog.records)


def test_frames_of_another_gain_are_used_with_the_stackers_own_sentence(
    tmp_path: Path, fake_siril: list[list[str]], caplog: pytest.LogCaptureFixture
) -> None:
    """Photometry does what stacking does, and says what stacking says."""
    library = made_up_library(tmp_path, flat_gain=100)
    frames = lights(tmp_path)

    calibrations = prepare(tmp_path, library, frames)

    assert calibrations[frames[0].path].flat_path is not None
    start = "No flat frames matched gain 0 and offset 10"
    assert any(sentence.startswith(start) for sentence in said(caplog.records))


def test_a_new_flat_changes_what_the_run_depends_on(tmp_path: Path) -> None:
    """A rerun is not skipped when the calibration files changed."""
    library = made_up_library(tmp_path)
    frames = lights(tmp_path)
    sessions = [SimpleNamespace(id="night", frame_paths=[frame.path for frame in frames])]
    by_path = {frame.path: frame for frame in frames}

    before = run_calibration.describe_calibration_choice(
        run_calibration.choose_calibration_batches(sessions, by_path, library)
    )
    library.add_flat_frame(camera_frame(tmp_path / "new_flat.fits", 31000.0, EXPTIME=1.0), "Scope A")
    after = run_calibration.describe_calibration_choice(
        run_calibration.choose_calibration_batches(sessions, by_path, library)
    )

    assert before != after
