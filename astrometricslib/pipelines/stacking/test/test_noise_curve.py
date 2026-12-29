"""Purpose: Test `measure_target_noise_curve`.

Description: The Siril driver is replaced by one that writes made-up stacks
with a known noise, so the measured curve can be compared with the true one.
No Siril runs and no library file is read.
"""

from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import numpy as np
import pytest
from astropy.io import fits
from scipy.ndimage import gaussian_filter

from astrometricslib._internal.drivers.calibration_library import CalibrationLibrary
from astrometricslib.foundation.errors import InvalidArgumentError, ProcessingError
from astrometricslib.models.processing_results import NoiseCurve
from astrometricslib.models.target import FrameCapture, FrameRecord, Target
from astrometricslib.pipelines.stacking import noise_curve
from astrometricslib.pipelines.stacking.noise_curve import measure_target_noise_curve, part_sizes

_SIDE = 900


class FakeStacks:
    """Writes stacks whose noise falls with the square root of the frames.

    Each part has its own brightness scale, as Siril's stacks do.
    """

    floor: ClassVar[float] = 0.0
    dropped: ClassVar[int] = 0
    star_count: ClassVar[int] = 60
    lights: ClassVar[list[str]] = []
    folders: ClassVar[list[str]] = []

    def __init__(self, folder: str, files: SimpleNamespace, siril_executable: str) -> None:
        self._folder = folder
        type(self).lights = list(files.lights)
        type(self).folders.append(folder)

    def align(self) -> int:
        """Give the frames that are left.

        Returns
        -------
        aligned : `int`
            All but the dropped ones.
        """
        return len(self.lights) - self.dropped

    def stack(self, counts: list[int], aligned: int) -> list[str]:
        """Write one picture for each count.

        Returns
        -------
        paths : `list` [`str`]
            The pictures.
        """
        generator = np.random.default_rng(5)
        light = np.zeros((_SIDE, _SIDE))
        rows, columns = np.meshgrid(np.arange(60, _SIDE - 60, 100), np.arange(60, _SIDE - 60, 100))
        for row, column in list(zip(rows.ravel(), columns.ravel(), strict=True))[: self.star_count]:
            light[row, column] = generator.uniform(20000, 60000)
        light = gaussian_filter(light, 1.3)
        paths = []
        for scale, count in enumerate(counts, 1):
            noise = generator.normal(0, np.hypot(20 / np.sqrt(count), self.floor), light.shape)
            path = str(Path(self._folder) / f"part_{count}.fits")
            fits.writeto(path, (scale * (1000 + light + noise)).astype(np.float32))
            paths.append(path)
        return paths


@pytest.fixture(autouse=True)
def fake_siril(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Replace the Siril driver, the work folder and the file header check."""
    monkeypatch.setattr(noise_curve, "PartialStacks", FakeStacks)
    monkeypatch.setattr(noise_curve, "siril_work_directory", lambda: str(tmp_path))
    monkeypatch.setattr(noise_curve, "frame_uses_color_filter_array", lambda path: False)
    for name, value in (("floor", 0.0), ("dropped", 0), ("star_count", 60), ("folders", [])):
        monkeypatch.setattr(FakeStacks, name, value)


def _frames(count: int, exposure_s: float = 60.0, filter_name: str = "Luminance") -> list[FrameRecord]:
    """Make frame records of one setting.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The records; their files do not exist.
    """
    capture = {"camera": "Cam", "filter": filter_name, "gain": 100, "offset": 10, "exposure_s": exposure_s}
    return [
        FrameRecord(path=f"/none/{exposure_s:g}_{number:03d}.fits", capture=FrameCapture(**capture))
        for number in range(count)
    ]


def _measure(tmp_path: Path, frames: list[FrameRecord]) -> NoiseCurve:
    """Measure the curve of some frames with an empty calibration library.

    Returns
    -------
    curve : `NoiseCurve`
        The curve.
    """
    library = CalibrationLibrary(
        app_config=SimpleNamespace(get_library_file_path=lambda name: str(tmp_path / name))
    )
    return measure_target_noise_curve(
        Target(id="Test", frames=frames),
        frames,
        calibration=lambda: library,
        config=SimpleNamespace(get_siril_executable=lambda: "siril-cli"),
    )


@pytest.mark.parametrize(("count", "sizes"), [(4, [2, 4]), (7, [3, 7]), (94, [2, 5, 11, 23, 47, 94])])
def test_each_point_has_twice_the_frames_of_the_one_before(count: int, sizes: list[int]) -> None:
    """The counts are halved down to two or three frames."""
    assert part_sizes(count) == sizes


def test_random_noise_alone_gives_the_ideal_gain(tmp_path: Path) -> None:
    """Twice the frames make stars 41% clearer, whatever each stack's scale."""
    curve = _measure(tmp_path, _frames(16))

    assert [point.frame_count for point in curve.points] == [2, 4, 8, 16]
    assert curve.points[0].relative_signal_to_noise == 1
    assert curve.points[-1].exposure_s == 16 * 60
    assert curve.points[-1].relative_signal_to_noise == pytest.approx(np.sqrt(8), rel=0.12)
    assert curve.points[0].relative_signal_to_noise_err is None
    for point in curve.points[1:]:
        assert 0 < point.relative_signal_to_noise_err < 0.12 * point.relative_signal_to_noise
    error = curve.last_doubling_gain_err
    assert 0 < error < 0.12
    assert curve.last_doubling_gain == pytest.approx(np.sqrt(2) - 1, abs=3 * error)


def test_noise_that_stays_makes_the_last_doubling_worth_little(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A noise floor shows as a small gain."""
    monkeypatch.setattr(FakeStacks, "floor", 20.0)
    assert _measure(tmp_path, _frames(16)).last_doubling_gain < 0.15


def test_the_order_is_mixed_and_always_the_same(tmp_path: Path) -> None:
    """The order does not follow the night or the order of the caller."""
    frames = _frames(16)
    _measure(tmp_path, frames)
    first = FakeStacks.lights
    _measure(tmp_path, frames[::-1])

    assert first == FakeStacks.lights
    assert sorted(first) == [frame.path for frame in frames]
    assert first != sorted(first)


def test_what_is_left_out_is_said_and_the_work_folder_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Other exposures, frames not lined up and missing darks are notes."""
    monkeypatch.setattr(FakeStacks, "dropped", 2)
    curve = _measure(tmp_path, [*_frames(10), *_frames(3, exposure_s=10.0)])

    assert curve.points[-1].frame_count == 8
    notes = " ".join(curve.notes)
    assert "3 frames with another exposure" in notes
    assert "2 frames could not be lined up" in notes
    assert "No dark frames" in notes
    assert FakeStacks.folders
    assert not any(Path(folder).exists() for folder in FakeStacks.folders)


@pytest.mark.parametrize(
    ("frames", "words"),
    [(_frames(3), "at least 4"), (_frames(8, filter_name="Star Analyzer 200"), "spectra")],
)
def test_frames_it_cannot_work_with_are_refused(
    tmp_path: Path, frames: list[FrameRecord], words: str
) -> None:
    """Too few frames and spectra are refused before Siril starts."""
    with pytest.raises(InvalidArgumentError, match=words):
        _measure(tmp_path, frames)
    assert not FakeStacks.folders


def test_a_color_camera_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The measurement is made for one channel."""
    monkeypatch.setattr(noise_curve, "frame_uses_color_filter_array", lambda path: True)
    with pytest.raises(InvalidArgumentError, match="mono"):
        _measure(tmp_path, _frames(8))


def test_a_field_without_enough_stars_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With too few stars there is no scale, so there is no curve."""
    monkeypatch.setattr(FakeStacks, "star_count", 3)
    with pytest.raises(ProcessingError, match="Too little to measure"):
        _measure(tmp_path, _frames(8))
