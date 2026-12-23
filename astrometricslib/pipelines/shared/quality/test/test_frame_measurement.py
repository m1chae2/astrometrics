"""Tests for the one-frame measurement in `frame_measurement.py`.

The frames are synthetic: Moffat stars of known width, stretch and angle on a
known sky, with a known gain and read noise, drawn with a fixed random seed.
One test also runs the measurement on a real M 13 golden frame (Git LFS) and
only checks that it runs and returns finite numbers.
"""

import importlib
import math
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from astropy.stats import sigma_clipped_stats

from astrometricslib.models.camera_profile import (
    CameraProfile,
    ProvenancedValue,
    ProvenanceKind,
    SensorSettingNoise,
    ValueProvenance,
)
from astrometricslib.models.quality.gate_result import GateStatus
from astrometricslib.models.quality.measurement import MeasurementStatus, QualityMeasurement
from astrometricslib.models.target import FrameCapture, FrameRecord
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.pipelines.shared.quality.clipped_frames import CLIPPED_FRAME_ZERO_FRACTION
from astrometricslib.pipelines.shared.quality.frame_measurement import (
    frame_subject_id,
    measure_clipped_mean_adu,
    measure_frame,
)
from astrometricslib.pipelines.shared.quality.metric_registry import get_metric_registry
from astrometricslib.pipelines.shared.quality.metrics import (
    FRAME_BACKGROUND_LEVEL,
    FRAME_DETECTED_REGION_COUNT,
    FRAME_FOCUSER_TEMPERATURE,
    FRAME_METRICS,
    FRAME_READ_NOISE_E,
    FRAME_SATURATED_PIXEL_FRACTION,
    FRAME_SENSOR_TEMPERATURE,
    FRAME_SKY_NOISE_E,
    FRAME_SKY_RATE_E_PER_S_PER_PX,
    FRAME_STAR_ELONGATION,
    FRAME_STAR_ELONGATION_ANGLE_DEG,
    FRAME_STAR_ELONGATION_COHERENCE,
    FRAME_STAR_WIDTH_MOFFAT_ARCSEC,
    FRAME_STAR_WIDTH_MOFFAT_PX,
    FRAME_STAR_WIDTH_REGION_PX,
)
from astrometricslib.pipelines.shared.quality.record_measurements import (
    check_measurement_against_registry,
)
from astrometricslib.pipelines.shared.quality.sky_electrons import (
    look_up_frame_sensor_noise,
    measure_sky_electrons,
)
from astrometricslib.pipelines.shared.quality.star_shapes import STAR_LIST_FAILED_REASON_PREFIX, StarShapes
from astrometricslib.pipelines.shared.quality.test.star_shape_support import even_star_shapes
from astrometricslib.test.golden import measurements as golden_measurements

# The camera setting of the synthetic frames, and the numbers the profile holds
# for it. The sky is 400 ADU above a bias level of 100 ADU.
GAIN_SETTING = 100
GAIN_E_PER_ADU = 0.5
READ_NOISE_E = 2.0
BIAS_LEVEL_ADU = 100.0
SKY_ABOVE_BIAS_ADU = 400.0
EXPOSURE_SECONDS = 20.0
PIXEL_SCALE_ARCSEC = 2.0
SATURATION_ADU = 60000.0
FRAME_SIZE = 700
TRUE_WIDTH_PX = 3.0

MEASURED_AT = datetime(2026, 10, 22, 6, 0, tzinfo=UTC)


def _profile(
    *, with_entry: bool = True, noise_kind: ProvenanceKind = ProvenanceKind.MEASURED
) -> CameraProfile:
    """Build a camera profile for the synthetic frames.

    Parameters
    ----------
    with_entry : `bool`, optional
        Whether the profile holds the noise entry for the frames' setting.
    noise_kind : `ProvenanceKind`, optional
        How the gain and read noise were obtained.

    Returns
    -------
    profile : `CameraProfile`
        A profile with a 16-bit clip ceiling.
    """
    provenance = ValueProvenance(kind=noise_kind, source="test synthetic frames")
    entries = (
        (
            SensorSettingNoise(
                gain=GAIN_SETTING,
                offset="0",
                binning="1x1",
                gain_e_per_adu=ProvenancedValue(value=GAIN_E_PER_ADU, provenance=provenance),
                read_noise_e=ProvenancedValue(value=READ_NOISE_E, provenance=provenance),
            ),
        )
        if with_entry
        else ()
    )
    datasheet = ValueProvenance(kind=ProvenanceKind.DATASHEET, source="test")
    return CameraProfile(
        camera_name="Test Camera",
        clip_ceiling_adu=ProvenancedValue(value=65535.0, provenance=datasheet),
        saturation_threshold_adu=ProvenancedValue(value=SATURATION_ADU, provenance=datasheet),
        sensor_noise=entries,
    )


def _frame_record(path: str, **overrides: object) -> FrameRecord:
    """Build the frame record of a synthetic frame.

    Parameters
    ----------
    path : `str`
        The frame's path.
    **overrides : `object`
        Fields to replace.

    Returns
    -------
    record : `FrameRecord`
        A record with the setting the profile knows.
    """
    fields: dict = {
        "path": path,
        "gain": GAIN_SETTING,
        "offset": "0",
        "exposure_s": str(EXPOSURE_SECONDS),
        "binning": 1,
        "started_at": 1_792_000_000.0,
        "pixel_scale_arcsec": PIXEL_SCALE_ARCSEC,
        "sensor_temperature_c": -10.0,
        "focuser_temperature_c": 12.5,
    }
    fields.update(overrides)
    return make_frame(**fields)


def _draw_stars(
    shape: tuple[int, int],
    star_count: int,
    fwhm_px: float,
    elongation: float,
    angle_rad: float,
    beta: float,
    seed: int,
) -> np.ndarray:
    """Draw Moffat stars onto an empty image, integrated over each pixel.

    Parameters
    ----------
    shape : `tuple` [`int`, `int`]
        The image shape.
    star_count : `int`
        The number of stars, placed at random.
    fwhm_px : `float`
        The geometric-mean width of each star.
    elongation : `float`
        The long axis divided by the short axis.
    angle_rad : `float`
        The long axis angle from the x axis toward the y axis.
    beta : `float`
        The Moffat power index.
    seed : `int`
        The random seed.

    Returns
    -------
    stars : `numpy.ndarray`
        The star light in ADU above the sky.
    """
    generator = np.random.default_rng(seed)
    image = np.zeros(shape)
    scale = 2.0 * math.sqrt(2.0 ** (1.0 / beta) - 1.0)
    alpha_major = fwhm_px * math.sqrt(elongation) / scale
    alpha_minor = fwhm_px / math.sqrt(elongation) / scale
    radius = int(max(fwhm_px * elongation * 6.0, 15))
    subsamples = 5
    offsets = (np.arange(subsamples) + 0.5) / subsamples - 0.5
    for _ in range(star_count):
        center_x = generator.uniform(20, shape[1] - 20)
        center_y = generator.uniform(20, shape[0] - 20)
        flux = 10 ** generator.uniform(4.3, 5.3)
        columns = np.arange(int(center_x) - radius, int(center_x) + radius + 1)
        rows = np.arange(int(center_y) - radius, int(center_y) + radius + 1)
        columns = columns[(columns >= 0) & (columns < shape[1])]
        rows = rows[(rows >= 0) & (rows < shape[0])]
        fine_x = (columns[:, None] + offsets[None, :]).ravel()
        fine_y = (rows[:, None] + offsets[None, :]).ravel()
        delta_x = fine_x[None, :] - center_x
        delta_y = fine_y[:, None] - center_y
        along = delta_x * math.cos(angle_rad) + delta_y * math.sin(angle_rad)
        across = -delta_x * math.sin(angle_rad) + delta_y * math.cos(angle_rad)
        profile = (1.0 + (along / alpha_major) ** 2 + (across / alpha_minor) ** 2) ** (-beta)
        profile = profile.reshape(len(rows), subsamples, len(columns), subsamples).mean(axis=(1, 3))
        profile *= flux / (math.pi * alpha_major * alpha_minor / (beta - 1.0))
        image[np.ix_(rows, columns)] += profile
    return image


def _make_frame_pixels(
    *,
    star_count: int = 90,
    fwhm_px: float = TRUE_WIDTH_PX,
    elongation: float = 1.0,
    angle_rad: float = 0.0,
    beta: float = 3.0,
    seed: int = 7,
) -> np.ndarray:
    """Make a frame in ADU: stars on a sky, with shot noise and read noise.

    Parameters
    ----------
    star_count : `int`, optional
        The number of stars.
    fwhm_px : `float`, optional
        The star width.
    elongation : `float`, optional
        The star stretch.
    angle_rad : `float`, optional
        The stretch angle.
    beta : `float`, optional
        The Moffat power index.
    seed : `int`, optional
        The random seed.

    Returns
    -------
    pixels : `numpy.ndarray`
        The frame in ADU, including the bias level. Shot noise follows the
        electrons (ADU times the gain); read noise is `READ_NOISE_E`.
    """
    shape = (FRAME_SIZE, FRAME_SIZE)
    signal_adu = _draw_stars(shape, star_count, fwhm_px, elongation, angle_rad, beta, seed)
    generator = np.random.default_rng(seed + 1)
    electrons = generator.poisson((signal_adu + SKY_ABOVE_BIAS_ADU) * GAIN_E_PER_ADU)
    electrons = electrons + generator.normal(0.0, READ_NOISE_E, shape)
    return electrons / GAIN_E_PER_ADU + BIAS_LEVEL_ADU


def _write_frame(folder: Path, pixels: np.ndarray, name: str = "M13_light_001.fits") -> str:
    """Write pixels to a FITS file in a lights-style folder.

    Parameters
    ----------
    folder : `pathlib.Path`
        The folder that stands for the frames root.
    pixels : `numpy.ndarray`
        The image.
    name : `str`, optional
        The file name.

    Returns
    -------
    path : `str`
        The file's path.
    """
    target_folder = folder / "lights" / "M 13" / "Scope" / "Camera"
    target_folder.mkdir(parents=True, exist_ok=True)
    path = target_folder / name
    fits.PrimaryHDU(data=pixels.astype(np.float32)).writeto(path)
    return str(path)


def _by_metric(measurements: list[QualityMeasurement]) -> dict[str, list[QualityMeasurement]]:
    """Group measurements by metric name.

    Returns
    -------
    grouped : `dict`
        Metric name to its measurements.
    """
    grouped: dict[str, list[QualityMeasurement]] = {}
    for measurement in measurements:
        grouped.setdefault(measurement.metric, []).append(measurement)
    return grouped


def _run(path: str, **overrides: object) -> list[QualityMeasurement]:
    """Run `measure_frame` on a synthetic frame with the usual arguments.

    Parameters
    ----------
    path : `str`
        The frame's path.
    **overrides : `object`
        Arguments of `measure_frame` to replace.

    Returns
    -------
    measurements : `list` of `QualityMeasurement`
        What `measure_frame` returned.
    """
    arguments: dict = {
        "path": path,
        "frame": _frame_record(path),
        "target_id": "M 13",
        "camera_profile": _profile(),
        "run_id": "run-1",
        "job_id": "job-1",
        "measured_at": MEASURED_AT,
        "capture_setting_id": 3,
        "bias_level_adu": BIAS_LEVEL_ADU,
        "star_shapes": even_star_shapes(TRUE_WIDTH_PX, star_count=400),
    }
    arguments.update(overrides)
    return measure_frame(**arguments)


@pytest.fixture(scope="module")
def round_frame_path(tmp_path_factory: pytest.TempPathFactory) -> str:
    """Write one round-star frame for the whole module.

    Returns
    -------
    path : `str`
        The frame's path.
    """
    return _write_frame(tmp_path_factory.mktemp("round"), _make_frame_pixels())


@pytest.fixture(scope="module")
def round_frame_result(round_frame_path: str) -> dict[str, list[QualityMeasurement]]:
    """Measure the round-star frame once.

    Returns
    -------
    grouped : `dict`
        The measurements by metric name.
    """
    return _by_metric(_run(round_frame_path))


def test_subject_id_keeps_the_path_below_the_target_folder() -> None:
    """The id is the target plus the path under its lights folder."""
    subject = frame_subject_id("/mnt/frames/lights/M 13/Scope/Camera/a.fits", "M 13")
    assert subject == "M 13/Scope/Camera/a.fits"


def test_subject_id_without_a_lights_folder_uses_only_the_file_name() -> None:
    """A path outside the library never leaks into the id."""
    assert frame_subject_id("/somewhere/else/a.fits", "M 13") == "M 13/a.fits"


def test_every_declared_frame_metric_is_returned_once(
    round_frame_result: dict[str, list[QualityMeasurement]],
) -> None:
    """A one-plane frame gives one measurement for each declared metric."""
    assert set(round_frame_result) == {spec.name for spec in FRAME_METRICS}
    assert all(len(rows) == 1 for rows in round_frame_result.values())


def test_every_measurement_passes_the_registry_check(
    round_frame_result: dict[str, list[QualityMeasurement]],
) -> None:
    """The write gate accepts everything `measure_frame` returns."""
    for rows in round_frame_result.values():
        for measurement in rows:
            check_measurement_against_registry(measurement)


def test_subject_carries_target_night_setting_and_run(
    round_frame_result: dict[str, list[QualityMeasurement]],
) -> None:
    """The subject and run fields are filled from the arguments."""
    row = round_frame_result[FRAME_BACKGROUND_LEVEL][0]
    assert row.subject.subject_id == "M 13/Scope/Camera/M13_light_001.fits"
    assert row.subject.target_id == "M 13"
    assert row.subject.capture_setting_id == 3
    assert row.subject.channel is None
    assert row.subject.observing_night_id is not None
    assert row.run_id == "run-1"
    assert row.job_id == "job-1"
    assert row.measured_at == MEASURED_AT


def test_star_width_is_recovered_in_pixels_and_arcseconds(
    round_frame_result: dict[str, list[QualityMeasurement]],
) -> None:
    """The frame gets the given star width; arcsec uses the scale."""
    width_px = round_frame_result[FRAME_STAR_WIDTH_MOFFAT_PX][0]
    width_arcsec = round_frame_result[FRAME_STAR_WIDTH_MOFFAT_ARCSEC][0]
    assert width_px.status == MeasurementStatus.MEASURED
    assert width_px.value == pytest.approx(TRUE_WIDTH_PX)
    assert width_px.sample_count is not None and width_px.sample_count >= 30
    assert width_px.uncertainty is not None and width_px.uncertainty < 0.1
    assert "400 stars" in width_px.reason
    assert width_arcsec.value == pytest.approx(width_px.value * PIXEL_SCALE_ARCSEC)
    assert "frame record" in width_arcsec.reason


def test_the_star_shape_rows_follow_the_star_list(
    round_frame_result: dict[str, list[QualityMeasurement]],
) -> None:
    """The elongation, its direction and every region come from the list."""
    assert round_frame_result[FRAME_STAR_ELONGATION][0].value == pytest.approx(1.05)
    assert round_frame_result[FRAME_STAR_ELONGATION_ANGLE_DEG][0].value == pytest.approx(30.0)
    for metric in FRAME_STAR_WIDTH_REGION_PX.values():
        assert round_frame_result[metric][0].value == pytest.approx(TRUE_WIDTH_PX)
    coherence = round_frame_result[FRAME_STAR_ELONGATION_COHERENCE][0]
    assert coherence.value is not None and 0.0 <= coherence.value <= 1.0


def test_sky_in_electrons_and_the_two_noise_parts(
    round_frame_result: dict[str, list[QualityMeasurement]],
) -> None:
    """Sky rate and the two noise parts follow from the inputs."""
    sky_electrons = SKY_ABOVE_BIAS_ADU * GAIN_E_PER_ADU
    rate = round_frame_result[FRAME_SKY_RATE_E_PER_S_PER_PX][0]
    noise = round_frame_result[FRAME_SKY_NOISE_E][0]
    read = round_frame_result[FRAME_READ_NOISE_E][0]
    assert rate.status == MeasurementStatus.MEASURED
    assert rate.value == pytest.approx(sky_electrons / EXPOSURE_SECONDS, rel=0.02)
    assert noise.value == pytest.approx(math.sqrt(sky_electrons), rel=0.02)
    assert read.value == READ_NOISE_E
    assert read.status == MeasurementStatus.MEASURED


def test_header_metrics_come_from_the_frame_record(
    round_frame_result: dict[str, list[QualityMeasurement]],
) -> None:
    """Both temperatures are copied from the record."""
    assert round_frame_result[FRAME_SENSOR_TEMPERATURE][0].value == pytest.approx(-10.0)
    assert round_frame_result[FRAME_FOCUSER_TEMPERATURE][0].value == pytest.approx(12.5)


def test_existing_metrics_agree_with_the_functions_that_define_them(
    round_frame_result: dict[str, list[QualityMeasurement]],
) -> None:
    """The background, saturation and region count are reported."""
    background = round_frame_result[FRAME_BACKGROUND_LEVEL][0].value
    assert background == pytest.approx(BIAS_LEVEL_ADU + SKY_ABOVE_BIAS_ADU, rel=0.01)
    assert round_frame_result[FRAME_SATURATED_PIXEL_FRACTION][0].value == pytest.approx(0.0)
    assert round_frame_result[FRAME_DETECTED_REGION_COUNT][0].value > 10


def test_assumed_gain_and_read_noise_are_stored_as_assumed(round_frame_path: str) -> None:
    """A gain or read noise that was not measured is stored as assumed."""
    rows = _by_metric(_run(round_frame_path, camera_profile=_profile(noise_kind=ProvenanceKind.ASSUMED)))
    for metric in (FRAME_SKY_RATE_E_PER_S_PER_PX, FRAME_SKY_NOISE_E, FRAME_READ_NOISE_E):
        assert rows[metric][0].status == MeasurementStatus.ASSUMED
        assert rows[metric][0].reason


def test_a_setting_missing_from_the_profile_gives_not_measured_sky_and_read_noise(
    round_frame_path: str,
) -> None:
    """No entry for the setting: no gain is applied and the reason says so."""
    rows = _by_metric(_run(round_frame_path, camera_profile=_profile(with_entry=False)))
    for metric in (FRAME_SKY_RATE_E_PER_S_PER_PX, FRAME_SKY_NOISE_E, FRAME_READ_NOISE_E):
        measurement = rows[metric][0]
        assert measurement.status == MeasurementStatus.NOT_MEASURED
        assert measurement.value is None
        assert "gain 100" in measurement.reason
    assert rows[FRAME_STAR_WIDTH_MOFFAT_PX][0].status == MeasurementStatus.MEASURED


def test_a_nearby_setting_is_not_borrowed(round_frame_path: str) -> None:
    """A frame at gain 101 does not use the entry for gain 100."""
    frame = _frame_record(round_frame_path, gain=101)
    rows = _by_metric(_run(round_frame_path, frame=frame))
    assert rows[FRAME_SKY_RATE_E_PER_S_PER_PX][0].status == MeasurementStatus.NOT_MEASURED


def test_no_camera_profile_gives_not_measured_where_the_profile_is_needed(round_frame_path: str) -> None:
    """Without a profile, the metrics that need it are not measured."""
    rows = _by_metric(_run(round_frame_path, camera_profile=None))
    for metric in (
        FRAME_SATURATED_PIXEL_FRACTION,
        FRAME_SKY_RATE_E_PER_S_PER_PX,
        FRAME_SKY_NOISE_E,
        FRAME_READ_NOISE_E,
    ):
        assert rows[metric][0].status == MeasurementStatus.NOT_MEASURED
        assert rows[metric][0].reason
    assert rows[FRAME_STAR_WIDTH_MOFFAT_PX][0].value is not None


def test_no_bias_level_gives_not_measured_sky_but_still_the_read_noise(round_frame_path: str) -> None:
    """The raw frame does not state its bias level, so the caller gives it."""
    rows = _by_metric(_run(round_frame_path, bias_level_adu=None))
    assert rows[FRAME_SKY_RATE_E_PER_S_PER_PX][0].status == MeasurementStatus.NOT_MEASURED
    assert "bias level" in rows[FRAME_SKY_RATE_E_PER_S_PER_PX][0].reason
    assert rows[FRAME_READ_NOISE_E][0].value == READ_NOISE_E


def test_no_pixel_scale_gives_not_measured_arcseconds_only(round_frame_path: str) -> None:
    """Without a pixel scale only the arcsecond width is not measured."""
    frame = _frame_record(round_frame_path, pixel_scale_arcsec=None)
    rows = _by_metric(_run(round_frame_path, frame=frame))
    assert rows[FRAME_STAR_WIDTH_MOFFAT_PX][0].status == MeasurementStatus.MEASURED
    assert rows[FRAME_STAR_WIDTH_MOFFAT_ARCSEC][0].status == MeasurementStatus.NOT_MEASURED
    assert "pixel scale" in rows[FRAME_STAR_WIDTH_MOFFAT_ARCSEC][0].reason


def test_a_frame_with_no_shape_keeps_its_width(round_frame_path: str) -> None:
    """Stars that Siril calls exactly round give a width and no elongation."""
    rows = _by_metric(_run(round_frame_path, star_shapes=even_star_shapes(TRUE_WIDTH_PX, 1.0)))
    assert rows[FRAME_STAR_WIDTH_MOFFAT_PX][0].value == pytest.approx(TRUE_WIDTH_PX)
    assert rows[FRAME_STAR_ELONGATION][0].status == MeasurementStatus.NOT_MEASURED
    assert "exactly round" in rows[FRAME_STAR_ELONGATION][0].reason


def test_a_failed_siril_leaves_the_other_metrics_measured(round_frame_path: str) -> None:
    """Only the star rows are missing, each with the reason."""
    failed = StarShapes(reason=f"{STAR_LIST_FAILED_REASON_PREFIX}: not found")
    rows = _by_metric(_run(round_frame_path, star_shapes=failed))
    assert rows[FRAME_BACKGROUND_LEVEL][0].value is not None
    for metric in (FRAME_STAR_WIDTH_MOFFAT_PX, FRAME_STAR_ELONGATION, *FRAME_STAR_WIDTH_REGION_PX.values()):
        assert rows[metric][0].status == MeasurementStatus.NOT_MEASURED
        assert rows[metric][0].reason == failed.reason


def test_missing_temperatures_are_not_measured(round_frame_path: str) -> None:
    """A record without temperatures gives not_measured rows, not zero."""
    frame = _frame_record(round_frame_path, sensor_temperature_c=None, focuser_temperature_c=None)
    rows = _by_metric(_run(round_frame_path, frame=frame))
    for metric in (FRAME_SENSOR_TEMPERATURE, FRAME_FOCUSER_TEMPERATURE):
        assert rows[metric][0].status == MeasurementStatus.NOT_MEASURED
        assert rows[metric][0].value is None


def test_an_unreadable_file_gives_not_measured_pixel_metrics_and_keeps_the_rest(tmp_path: Path) -> None:
    """A file that is not FITS does not raise; the header metrics return."""
    bad = tmp_path / "lights" / "M 13" / "Scope" / "Camera" / "bad.fits"
    bad.parent.mkdir(parents=True)
    bad.write_text("this is not a FITS file")
    rows = _by_metric(_run(str(bad)))
    assert rows[FRAME_BACKGROUND_LEVEL][0].status == MeasurementStatus.NOT_MEASURED
    assert "could not be read" in rows[FRAME_BACKGROUND_LEVEL][0].reason
    assert rows[FRAME_SENSOR_TEMPERATURE][0].value == pytest.approx(-10.0)
    assert rows[FRAME_READ_NOISE_E][0].value == READ_NOISE_E


def test_a_frame_stored_as_color_planes_is_measured_per_plane(tmp_path: Path) -> None:
    """Three planes give a sky for each of R, G and B, and one star width."""
    plane = _make_frame_pixels(star_count=40)
    cube = np.stack([plane, plane * 1.0, plane * 1.0])
    path = _write_frame(tmp_path, cube)
    rows = _by_metric(_run(path))
    assert sorted(row.subject.channel for row in rows[FRAME_SKY_RATE_E_PER_S_PER_PX]) == ["B", "G", "R"]
    assert [row.subject.channel for row in rows[FRAME_BACKGROUND_LEVEL]] == [None]
    assert [row.subject.channel for row in rows[FRAME_STAR_WIDTH_MOFFAT_PX]] == [None]


def test_a_raw_mosaic_is_measured_as_it_is_and_says_so(tmp_path: Path) -> None:
    """A frame with a BAYERPAT card keeps one plane and notes the mix."""
    pixels = _make_frame_pixels(star_count=40)
    target_folder = tmp_path / "lights" / "M 13" / "Scope" / "Camera"
    target_folder.mkdir(parents=True)
    path = target_folder / "mosaic.fits"
    header = fits.Header()
    header["BAYERPAT"] = "RGGB"
    fits.PrimaryHDU(data=pixels.astype(np.float32), header=header).writeto(path)
    rows = _by_metric(_run(str(path)))
    assert [row.subject.channel for row in rows[FRAME_STAR_WIDTH_MOFFAT_PX]] == [None]
    assert "mosaic" in rows[FRAME_SKY_RATE_E_PER_S_PER_PX][0].reason


def test_the_sky_is_not_quantized_when_the_sensor_stores_steps_of_four() -> None:
    """A clipped mean varies smoothly; the clipped median jumps in steps."""
    generator = np.random.default_rng(1)
    sky_levels = 800.0 + 0.5 * np.arange(8)
    means = []
    medians = []
    for level in sky_levels:
        electrons = generator.poisson(level * 0.5, (300, 300))
        # A 14-bit sensor in a 16-bit file: stored values are multiples of 4.
        stored = 4.0 * np.round(electrons / 0.5 / 4.0)
        means.append(measure_clipped_mean_adu(stored))
        medians.append(float(sigma_clipped_stats(stored, sigma=3.0)[1]))

    steps = np.diff(means)

    assert np.all(steps > 0.0)
    assert np.allclose(steps, 0.5, atol=0.5)
    assert len({round(value, 2) for value in means}) == len(means)
    # The median of the same data sits on multiples of 4 and takes few values.
    assert all(value == pytest.approx(4.0 * round(value / 4.0)) for value in medians)
    assert len(set(medians)) <= 3


def test_the_clipped_mean_ignores_stars_and_hot_pixels() -> None:
    """Bright outliers are clipped, so they do not raise the level."""
    plane = np.random.default_rng(2).normal(500.0, 5.0, (200, 200))
    plane[:3, :3] = 60000.0

    assert measure_clipped_mean_adu(plane) == pytest.approx(500.0, abs=0.5)


def test_a_frame_with_no_sensor_temperature_has_an_assumed_sky(round_frame_path: str) -> None:
    """No CCD-TEMP means no set-point cooling is known; the sky is assumed."""
    frame = _frame_record(round_frame_path, sensor_temperature_c=None)
    rows = _by_metric(_run(round_frame_path, frame=frame))

    for metric in (FRAME_SKY_RATE_E_PER_S_PER_PX, FRAME_SKY_NOISE_E):
        assert rows[metric][0].status == MeasurementStatus.ASSUMED
        assert "uncooled" in rows[metric][0].reason
        assert "dark current" in rows[metric][0].reason
    # Read noise does not depend on the cooling and stays measured.
    assert rows[FRAME_READ_NOISE_E][0].status == MeasurementStatus.MEASURED


def test_measuring_a_frame_writes_nothing(tmp_path: Path) -> None:
    """The file and its folder are unchanged afterwards."""
    path = _write_frame(tmp_path, _make_frame_pixels(star_count=40))
    folder = Path(path).parent

    def listing() -> list[tuple[str, int, int]]:
        """List the folder with each file's change time and size.

        Returns
        -------
        listing : `list` of `tuple`
            Name, change time and size of every entry.
        """
        return sorted(
            (entry.name, entry.stat().st_mtime_ns, entry.stat().st_size) for entry in folder.iterdir()
        )

    before = listing()
    _run(path)
    after = listing()
    assert before == after


def test_sky_electrons_refuses_a_background_below_the_bias() -> None:
    """A background at or under the bias level gives no negative sky."""
    gain = ProvenancedValue(value=0.5, provenance=ValueProvenance(kind=ProvenanceKind.MEASURED, source="x"))
    sky = measure_sky_electrons(90.0, 100.0, gain, 10.0, "")
    assert sky.rate_e_per_s_per_px is None
    assert "not above the bias level" in sky.reason


def test_sky_electrons_refuses_a_missing_exposure_time() -> None:
    """Without an exposure time the rate cannot be given."""
    gain = ProvenancedValue(value=0.5, provenance=ValueProvenance(kind=ProvenanceKind.MEASURED, source="x"))
    sky = measure_sky_electrons(500.0, 100.0, gain, None, "")
    assert sky.rate_e_per_s_per_px is None
    assert "exposure" in sky.reason


def test_lookup_reports_a_profile_entry_that_holds_only_a_gain() -> None:
    """An entry with a gain and no read noise gives the gain and a reason."""
    provenance = ValueProvenance(kind=ProvenanceKind.MEASURED, source="x")
    profile = CameraProfile(
        camera_name="Test Camera",
        clip_ceiling_adu=ProvenancedValue(value=65535.0, provenance=provenance),
        saturation_threshold_adu=ProvenancedValue(value=60000.0, provenance=provenance),
        sensor_noise=(
            SensorSettingNoise(
                gain=GAIN_SETTING,
                gain_e_per_adu=ProvenancedValue(value=0.5, provenance=provenance),
            ),
        ),
    )
    gain, read_noise, reason = look_up_frame_sensor_noise(profile, _frame_record("x.fits"))
    assert gain is not None
    assert gain.value == pytest.approx(0.5)
    assert read_noise is None
    assert "no read noise" in reason


def test_every_new_metric_names_a_function_that_exists() -> None:
    """The seven new declarations each name a function that exists."""
    registry = get_metric_registry()
    for name in (
        FRAME_STAR_WIDTH_MOFFAT_PX,
        FRAME_STAR_WIDTH_MOFFAT_ARCSEC,
        FRAME_STAR_ELONGATION,
        FRAME_STAR_ELONGATION_ANGLE_DEG,
        FRAME_SKY_RATE_E_PER_S_PER_PX,
        FRAME_SKY_NOISE_E,
        FRAME_READ_NOISE_E,
    ):
        module_path, function_name = registry.get(name).computed_by.rsplit(".", 1)
        assert module_path.startswith("pipelines.shared.quality.")
        module = importlib.import_module(f"astrometricslib.{module_path}")
        assert callable(getattr(module, function_name))


GOLDEN_FRAME = golden_measurements.SAMPLE_FOLDER / f"{golden_measurements.DETECTION_FRAME}.fits"


def _golden_frame_is_present() -> bool:
    """Say whether the M 13 golden frame is the real file.

    Returns
    -------
    present : `bool`
        `True` when the file exists and is not a Git LFS pointer.
    """
    if not GOLDEN_FRAME.exists():
        return False
    with GOLDEN_FRAME.open("rb") as handle:
        return not handle.read(64).startswith(golden_measurements.LFS_POINTER_PREFIX)


@pytest.mark.skipif(not _golden_frame_is_present(), reason="M 13 golden frame not present (run git lfs pull)")
def test_a_real_golden_frame_runs_and_returns_finite_values() -> None:
    """A real 3008 x 3008 frame is measured without an error."""
    with fits.open(GOLDEN_FRAME, memmap=False) as hdul:
        header = hdul[0].header
    record = FrameRecord(
        path=str(GOLDEN_FRAME),
        capture=FrameCapture(
            gain=0,
            offset=0,
            exposure_s=str(header["EXPTIME"]),
            binning=1,
            pixel_scale_arcsec=float(header["SCALE"]),
            sensor_temperature_c=float(header["CCD-TEMP"]),
            focuser_temperature_c=float(header["FOCUSTEM"]),
            started_at=1_792_000_000.0,
        ),
    )
    provenance = ValueProvenance(kind=ProvenanceKind.ASSUMED, source="test values, not the camera's")
    datasheet = ValueProvenance(kind=ProvenanceKind.DATASHEET, source="test")
    profile = CameraProfile(
        camera_name="Test ASI533MM",
        clip_ceiling_adu=ProvenancedValue(value=65535.0, provenance=datasheet),
        saturation_threshold_adu=ProvenancedValue(value=65000.0, provenance=datasheet),
        sensor_noise=(
            SensorSettingNoise(
                gain="0",
                offset="0",
                binning="1x1",
                gain_e_per_adu=ProvenancedValue(value=0.9, provenance=provenance),
                read_noise_e=ProvenancedValue(value=3.0, provenance=provenance),
            ),
        ),
    )
    measurements = measure_frame(
        str(GOLDEN_FRAME),
        record,
        "M 13",
        profile,
        run_id="golden",
        job_id=None,
        measured_at=MEASURED_AT,
        capture_setting_id=None,
        bias_level_adu=100.0,
        star_shapes=even_star_shapes(TRUE_WIDTH_PX),
    )
    by_metric = _by_metric(measurements)
    assert set(by_metric) == {spec.name for spec in FRAME_METRICS}
    for rows in by_metric.values():
        for measurement in rows:
            if measurement.status != MeasurementStatus.NOT_MEASURED:
                assert measurement.value is not None and math.isfinite(measurement.value)
    assert by_metric[FRAME_STAR_WIDTH_MOFFAT_PX][0].status == MeasurementStatus.MEASURED


def _profile_at_offset_ten() -> CameraProfile:
    """Build a profile whose only entry is at offset 10, measured.

    Returns
    -------
    profile : `CameraProfile`
        The profile; the test frames are at offset 0.
    """
    profile = _profile()
    entry = profile.sensor_noise[0].model_copy(update={"offset": "10"})
    return profile.model_copy(update={"sensor_noise": (entry,)})


def test_lookup_uses_another_offset_only_for_a_frame_known_to_be_unclipped() -> None:
    """The offset fallback needs clipped_at_zero=False; its source says so."""
    profile = _profile_at_offset_ten()
    record = _frame_record("x.fits")
    assert look_up_frame_sensor_noise(profile, record)[1] is None
    assert look_up_frame_sensor_noise(profile, record, clipped_at_zero=True)[1] is None
    gain, read_noise, reason = look_up_frame_sensor_noise(profile, record, clipped_at_zero=False)
    assert reason == ""
    assert gain.value == GAIN_E_PER_ADU
    assert read_noise.provenance.kind == ProvenanceKind.MEASURED
    assert "offset fallback" in read_noise.provenance.source


def test_measure_frame_uses_the_offset_fallback_for_an_unclipped_frame(round_frame_path: str) -> None:
    """A frame with no zero pixels borrows offset 10 gain and read noise."""
    rows = _by_metric(
        _run(
            round_frame_path,
            camera_profile=_profile_at_offset_ten(),
            clipped_zero_fraction_limit=CLIPPED_FRAME_ZERO_FRACTION.default,
        )
    )
    assert rows[FRAME_READ_NOISE_E][0].status == MeasurementStatus.MEASURED
    assert "offset fallback" in rows[FRAME_READ_NOISE_E][0].reason
    assert rows[FRAME_SKY_RATE_E_PER_S_PER_PX][0].status == MeasurementStatus.MEASURED


def test_measure_frame_refuses_the_offset_fallback_without_a_limit_or_for_a_clipped_frame(
    round_frame_path: str, tmp_path: Path
) -> None:
    """With no limit, or 30% zero pixels, there is no gain or read noise."""
    rows = _by_metric(_run(round_frame_path, camera_profile=_profile_at_offset_ten()))
    assert rows[FRAME_READ_NOISE_E][0].status == MeasurementStatus.NOT_MEASURED
    pixels = _make_frame_pixels()
    pixels[:, : int(0.3 * pixels.shape[1])] = 0.0
    clipped_path = _write_frame(tmp_path, pixels)
    rows = _by_metric(
        _run(
            clipped_path,
            camera_profile=_profile_at_offset_ten(),
            clipped_zero_fraction_limit=CLIPPED_FRAME_ZERO_FRACTION.default,
        )
    )
    assert rows[FRAME_READ_NOISE_E][0].status == MeasurementStatus.NOT_MEASURED
    assert "clipped at zero" in rows[FRAME_READ_NOISE_E][0].reason


def _mark_synthetic(path: str, value: object) -> None:
    """Set the ``SYNTHETC`` header card of a frame file.

    Parameters
    ----------
    path : `str`
        The frame's path.
    value : `object`
        The card value.
    """
    with fits.open(path, mode="update") as hdus:
        hdus[0].header["SYNTHETC"] = value


def test_a_synthetic_frame_gets_a_warning_that_a_job_can_list(tmp_path: Path) -> None:
    """SYNTHETC adds one failed notice row; a real frame gets none."""
    path = _write_frame(tmp_path, _make_frame_pixels())
    assert "frame.notice_synthetic" not in _by_metric(_run(path))

    _mark_synthetic(path, True)
    rows = _by_metric(_run(path))["frame.notice_synthetic"]

    assert len(rows) == 1
    notice = rows[0]
    assert notice.check_outcome == GateStatus.FAILED
    assert "do not describe a real sky" in notice.reason
    check_measurement_against_registry(notice)


def test_a_false_synthetic_card_adds_no_warning(tmp_path: Path) -> None:
    """``SYNTHETC = F`` is a real frame."""
    path = _write_frame(tmp_path, _make_frame_pixels())
    _mark_synthetic(path, False)
    assert "frame.notice_synthetic" not in _by_metric(_run(path))
