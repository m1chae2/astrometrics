"""Tests for the sharpening of the bright parts in the stack preview.

Neither Siril nor StarNet is started. A stand-in reads the scripts the module
asks for and writes what those programs would: a star shape, a starless
picture, and "deconvolved" pictures whose noise rises by a known amount per
step.
"""

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits
from scipy import ndimage

from astrometricslib._internal.drivers.siril.core import script_run
from astrometricslib.foundation.run_abandonment import RunAbandonedError
from astrometricslib.pipelines.stacking.post_processing import preview_sharpen
from astrometricslib.pipelines.stacking.post_processing.preview_sharpen import (
    add_detail_in_local_color,
    blend_weight,
    choose_iterations,
    emptiest_square,
    sharpen_bright_parts,
    sharpening_category,
    sharpening_skip_reason,
)

SIZE = 256
SKY = 0.05
NOISE = 0.0003
STAR_PLACES = ((40, 40), (40, 200), (200, 60), (128, 140))


def _nebula(amplitude: float = 0.05) -> np.ndarray:
    """Make a sky with noise and a soft bright cloud with fine ripples.

    Returns
    -------
    picture : `numpy.ndarray`
        The picture without stars.
    """
    rows, columns = np.mgrid[0:SIZE, 0:SIZE]
    cloud = amplitude * np.exp(-((rows - 128.0) ** 2 + (columns - 128.0) ** 2) / (2 * 20.0**2))
    ripples = 1.0 + 0.2 * np.sin(columns / 2.0)
    noise = np.random.default_rng(1).normal(0.0, NOISE, (SIZE, SIZE))
    return (SKY + cloud * ripples + noise).astype(np.float32)


def _stars() -> np.ndarray:
    """Make the light of a few stars.

    Returns
    -------
    stars : `numpy.ndarray`
        The stars alone.
    """
    stars = np.zeros((SIZE, SIZE), dtype=np.float32)
    for row, column in STAR_PLACES:
        stars[row, column] = 3.0
    return ndimage.gaussian_filter(stars, 1.3).astype(np.float32)


class _Programs:
    """A stand-in for Siril with StarNet, which runs the module's scripts."""

    def __init__(
        self,
        stars: np.ndarray,
        gain_per_step: float = 0.049,
        star_count: int = 80,
        starnet_works: bool = True,
        deconvolution_works: bool = True,
    ) -> None:
        """Choose what the programs find and how they behave."""
        self.stars = stars
        self.gain_per_step = gain_per_step
        self.star_count = star_count
        self.starnet_works = starnet_works
        self.deconvolution_works = deconvolution_works
        self.scripts: list[list[str]] = []
        self.full_steps: list[int] = []

    def run(
        self, folder: str, commands: list[str], siril_executable: str, timeout_seconds: float = 0.0
    ) -> bool:
        """Act like Siril for one script.

        Returns
        -------
        succeeded : `bool`
            Whether this stand-in was told to succeed.
        """
        self.scripts.append(commands)
        work = Path(folder)
        if "findstar" in commands:
            script_run._last_siril_output.set(
                "log: Found 100 Gaussian profile stars in image, channel #0 (FWHM 3.000000)\n"
                f"log: Found {self.star_count} suitably bright, non-saturated stars.\n"
            )
            fits.writeto(work / "psf.fits", np.ones((15, 15), dtype=np.float32), overwrite=True)
            return True
        if "starnet -stretch" in commands:
            if not self.starnet_works:
                return False
            linear = fits.getdata(work / "linear.fits", memmap=False)
            # The module may have scaled the picture down into 0 to 1.
            scale = max(1.0, float(self.picture.max()))
            starless = (linear - self.stars / scale).astype(np.float32)
            fits.writeto(work / "starless_linear.fits", starless, overwrite=True)
            fits.writeto(work / "starmask_linear.fits", linear - starless, overwrite=True)
            return True
        if not self.deconvolution_works:
            return False
        source = ""
        steps = 0
        for command in commands:
            if command.startswith("load "):
                source = command.split('"')[1]
            elif command.startswith("rl "):
                steps = int(command.split("-iters=")[1].split()[0])
            elif command.startswith("save "):
                data = fits.getdata(work / source, memmap=False).astype(np.float64)
                name = command.split('"')[1]
                if source == "sky.fits":
                    middle = np.median(data)
                    result = middle + (data - middle) * (1.0 + self.gain_per_step * steps)
                else:
                    self.full_steps.append(steps)
                    result = data + 0.5 * (data - ndimage.gaussian_filter(data, 2.0))
                fits.writeto(work / f"{name}.fits", result.astype(np.float32), overwrite=True)
        return True

    def install(self, monkeypatch: pytest.MonkeyPatch, picture: np.ndarray) -> None:
        """Put the stand-in in place of Siril and say StarNet is set up."""
        self.picture = picture
        monkeypatch.setattr(preview_sharpen, "run_siril_script", self.run)
        monkeypatch.setattr(preview_sharpen, "starnet_is_set_up", lambda siril_executable: True)


def _sharpen(
    tmp_path: Path, data: np.ndarray, programs: _Programs, monkeypatch: pytest.MonkeyPatch
) -> tuple[preview_sharpen.SharpenOutcome, np.ndarray | None]:
    """Run the step on a picture with the stand-in programs.

    Returns
    -------
    outcome : `SharpenOutcome`
        What the step reports.
    result : `numpy.ndarray` or `None`
        The written picture, or `None`.
    """
    fits.writeto(tmp_path / "input.fits", data, overwrite=True)
    programs.install(monkeypatch, data if data.ndim == 2 else data.mean(axis=0))
    outcome = sharpen_bright_parts(
        str(tmp_path / "input.fits"), str(tmp_path / "output.fits"), str(tmp_path / "work"), "siril-cli"
    )
    output = tmp_path / "output.fits"
    return outcome, fits.getdata(output, memmap=False) if output.exists() else None


def test_only_the_bright_cloud_changes_and_the_stars_stay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sky keeps its exact pixels and the stars their light."""
    stars = _stars()
    data = _nebula() + stars
    programs = _Programs(stars)

    outcome, result = _sharpen(tmp_path, data, programs, monkeypatch)

    assert outcome.applied, outcome.reason
    assert result is not None
    # The corners are empty sky, stars included.
    for row, column in STAR_PLACES[:3]:
        patch = (slice(row - 8, row + 9), slice(column - 8, column + 9))
        np.testing.assert_array_equal(result[patch], data[patch])
    np.testing.assert_array_equal(result[:64, 64:192], data[:64, 64:192])
    assert np.abs(result[100:156, 100:156] - data[100:156, 100:156]).max() > 5 * NOISE
    # The star on the cloud: only the light under it changed, not its own.
    change = result - data
    starless_data = data - stars
    expected = 0.5 * (starless_data - ndimage.gaussian_filter(starless_data.astype(np.float64), 2.0))
    assert change[128, 140] == pytest.approx(expected[128, 140], abs=NOISE)


def test_the_steps_are_the_most_that_keep_the_noise_within_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A gain of 1 + 0.049 per step allows four steps under 1.2."""
    stars = _stars()
    programs = _Programs(stars, gain_per_step=0.049)

    outcome, _ = _sharpen(tmp_path, _nebula() + stars, programs, monkeypatch)

    assert outcome.iterations == 4
    assert programs.full_steps == [4]
    assert outcome.noise_gain == pytest.approx(1.196, abs=0.002)
    assert outcome.star_count == 80
    assert outcome.star_width_pixels == pytest.approx(3.0)


def test_no_more_than_four_steps_are_taken_however_little_the_noise_rises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A gain of 1 percent per step would allow many more."""
    stars = _stars()
    programs = _Programs(stars, gain_per_step=0.01)

    outcome, _ = _sharpen(tmp_path, _nebula() + stars, programs, monkeypatch)

    assert outcome.iterations == 4
    assert programs.full_steps == [4]


def test_a_first_step_that_raises_the_noise_too_much_skips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No step is taken when one alone goes over the limit."""
    stars = _stars()

    outcome, result = _sharpen(tmp_path, _nebula() + stars, _Programs(stars, gain_per_step=0.5), monkeypatch)

    assert not outcome.applied
    assert not outcome.failed
    assert outcome.reason.startswith("even one step would raise the sky noise")
    assert result is None


def test_a_color_picture_keeps_its_colors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The change is split over the channels in the local color."""
    stars = _stars()
    cloud = _nebula() - SKY
    data = np.stack([SKY + 1.5 * cloud, SKY + 1.0 * cloud, SKY + 0.5 * cloud]).astype(np.float32) + stars

    outcome, result = _sharpen(tmp_path, data, _Programs(stars), monkeypatch)

    assert outcome.applied, outcome.reason
    assert result is not None
    change = result - data
    bright = (slice(115, 142), slice(100, 130))
    assert np.abs(change[1][bright]).max() > 5 * NOISE
    np.testing.assert_allclose(change[0][bright], 1.5 * change[1][bright], atol=3 * NOISE)
    np.testing.assert_allclose(change[2][bright], 0.5 * change[1][bright], atol=3 * NOISE)
    np.testing.assert_array_equal(result[:, :64, 64:192], data[:, :64, 64:192])


def test_the_brightness_gets_the_whole_change_in_color() -> None:
    """The three shares average 1, whatever the local color is."""
    data = np.stack([np.full((32, 32), level, dtype=np.float32) for level in (0.1, 0.1, 0.1)])
    data[0, 8:24, 8:24] += 0.2
    detail = np.zeros((32, 32), dtype=np.float32)
    detail[16, 16] = 0.01

    result = add_detail_in_local_color(data, detail, 1.0)

    assert (result - data).mean(axis=0)[16, 16] == pytest.approx(0.01)


def test_bright_star_values_above_one_come_out_on_the_same_scale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A star above 1 is scaled down for Siril, and the result scaled back."""
    stars = _stars() * 10.0
    data = _nebula() + stars
    assert data.max() > 1.0

    outcome, result = _sharpen(tmp_path, data, _Programs(stars), monkeypatch)

    assert outcome.applied, outcome.reason
    assert result is not None
    np.testing.assert_array_equal(result[:64, 64:192], data[:64, 64:192])
    assert np.median(result) == pytest.approx(np.median(data), abs=NOISE)


@pytest.mark.parametrize(
    ("programs_options", "failed", "reason"),
    [
        ({"star_count": 12}, False, "too few good stars for the star shape: 12, at least 30 are needed"),
        ({"starnet_works": False}, True, "StarNet gave no starless picture"),
        ({"deconvolution_works": False}, True, "Siril could not measure the noise it adds"),
    ],
)
def test_a_step_that_cannot_run_writes_nothing(
    programs_options: dict, failed: bool, reason: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each reason is reported, and only what went wrong counts as failed."""
    stars = _stars()

    outcome, result = _sharpen(tmp_path, _nebula() + stars, _Programs(stars, **programs_options), monkeypatch)

    assert (outcome.applied, outcome.failed, outcome.reason) == (False, failed, reason)
    assert result is None


def test_a_picture_with_hardly_any_signal_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cloud no brighter than the noise is not sharpened."""
    stars = _stars()

    outcome, result = _sharpen(tmp_path, _nebula(amplitude=NOISE) + stars, _Programs(stars), monkeypatch)

    assert not outcome.applied
    assert not outcome.failed
    assert outcome.reason.startswith("too little signal")
    assert result is None


def test_a_stack_in_camera_counts_is_left_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Values that are not Siril's 0 to 1 scale are not sharpened."""
    stars = _stars()

    outcome, _ = _sharpen(tmp_path, (_nebula() + stars) * 10000.0, _Programs(stars), monkeypatch)

    assert outcome.reason == "the stack's values are not on Siril's 0 to 1 scale"


def test_without_starnet_nothing_is_started(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A computer without StarNet skips the step with no failure."""
    programs = _Programs(_stars())
    programs.install(monkeypatch, _nebula())
    monkeypatch.setattr(preview_sharpen, "starnet_is_set_up", lambda siril_executable: False)

    outcome = sharpen_bright_parts(
        str(tmp_path / "input.fits"), str(tmp_path / "output.fits"), str(tmp_path / "work"), "siril-cli"
    )

    assert (outcome.failed, outcome.reason) == (False, "StarNet is not set up in Siril")
    assert programs.scripts == []


def test_an_unreadable_picture_is_a_failure_not_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever goes wrong, the preview gets an answer, not an exception."""
    _Programs(_stars()).install(monkeypatch, _nebula())
    (tmp_path / "input.fits").write_bytes(b"not a picture")

    outcome = sharpen_bright_parts(
        str(tmp_path / "input.fits"), str(tmp_path / "output.fits"), str(tmp_path / "work"), "siril-cli"
    )

    assert not outcome.applied
    assert outcome.failed


def test_a_cancelled_job_is_passed_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cancelling is not treated as a sharpening that failed."""

    def cancelled(siril_executable: str) -> bool:
        """Act like a job that was given up on.

        Raises
        ------
        RunAbandonedError
            Always.
        """
        raise RunAbandonedError("cancelled")

    monkeypatch.setattr(preview_sharpen, "starnet_is_set_up", cancelled)

    with pytest.raises(RunAbandonedError):
        sharpen_bright_parts("a.fits", "b.fits", str(tmp_path), "siril-cli")


@pytest.mark.parametrize(
    ("gains", "steps"),
    [([1.05, 1.1, 1.19, 1.25], 3), ([1.3, 1.1], 0), ([1.0, 1.0, 1.0], 3), ([1.1, float("nan"), 1.0], 1)],
)
def test_the_steps_stop_before_the_first_that_goes_over(gains: list[float], steps: int) -> None:
    """A later step that happens to read lower is not taken."""
    assert choose_iterations(gains, 1.2) == steps


def test_the_blend_is_nothing_in_the_sky_and_full_on_strong_signal() -> None:
    """The weight rises smoothly from 6 to 30 noise widths above the sky."""
    signal = np.array([0.0, 6.0, 18.0, 30.0, 100.0]) * NOISE + SKY

    weight = blend_weight(signal, SKY, NOISE)

    np.testing.assert_allclose(weight, [0.0, 0.0, 0.5, 1.0, 1.0], atol=1e-6)


def test_the_noise_is_measured_in_the_emptiest_square_with_data() -> None:
    """A blank border is not taken for empty sky."""
    smoothed = np.full((100, 100), 2.0)
    smoothed[60:, 60:] = 1.0
    smoothed[:40, :40] = 0.0
    has_data = np.ones((100, 100), dtype=bool)
    has_data[:40, :40] = False

    assert emptiest_square(smoothed, has_data, 40) == (slice(60, 100), slice(60, 100))
    assert emptiest_square(smoothed, np.zeros((100, 100), dtype=bool), 40) is None


@pytest.mark.parametrize(
    ("category", "reason"),
    [
        ("nebula", None),
        ("galaxy", None),
        ("cluster", None),
        ("globular_cluster", "the target is a globular cluster"),
        ("star", "the target is a star"),
        ("solar_system", "the target is a planet, the Moon, the Sun or a comet"),
        (None, "the target's kind is not known"),
    ],
)
def test_each_kind_of_target_has_its_reason(category: str | None, reason: str | None) -> None:
    """An open cluster goes on too: it may hold a nebula, as M 45 does."""
    assert sharpening_skip_reason(True, None, category) == reason


@pytest.mark.parametrize(
    ("target_id", "code", "category"),
    [
        ("M 13", "GlC", "globular_cluster"),
        ("M 13", "Gl?", "globular_cluster"),
        ("M 45", "Cl+N", "cluster"),
        ("M 67", "OpC", "cluster"),
        ("NGC 6888", "HII", "nebula"),
        ("M 81", "Sy2", "galaxy"),
        ("Vega", "dS*", "star"),
        ("Mars", None, "solar_system"),
        ("Navi", None, None),
    ],
)
def test_the_plain_kind_of_the_target_decides(
    target_id: str, code: str | None, category: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The code is the one the app names the target by, not SIMBAD's alone."""
    monkeypatch.setattr(preview_sharpen, "target_kind_code", lambda target: code)

    assert sharpening_category(SimpleNamespace(id=target_id)) == category
