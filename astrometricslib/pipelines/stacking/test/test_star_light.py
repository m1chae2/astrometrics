"""Purpose: Test the cloud rule that compares the light of the same stars.

Description: Each test writes small synthetic pictures of one star field, has
`raw_frame_check.measure_raw_frame` read them, and judges them with the live
check or the stacker's set-aside rules. A cloud is a picture whose stars are
as sharp as before but give less light, under a brighter sky.
"""

from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib._internal.drivers.frame_check_store import FrameCheckStore
from astrometricslib.models.target import FrameRecord, Target
from astrometricslib.models.test.frame_support import make_frame
from astrometricslib.pipelines.shared.quality import kept_frame_checks
from astrometricslib.pipelines.stacking import live_check
from astrometricslib.pipelines.stacking.pre_processing import star_light
from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import find_frames_to_set_aside

START = 1_800_000_000.0
SIZE_PX = 768


class _Sky:
    """A night of synthetic pictures of one star field."""

    def __init__(self, folder: Path) -> None:
        """Choose the stars and start with no picture."""
        self.folder = folder
        self.target = Target(id="M 81")
        generator = np.random.default_rng(3)
        self.places = generator.uniform(40, SIZE_PX - 40, (60, 2))
        self.peaks = generator.uniform(600, 20000, 60)

    def add(
        self,
        light: float = 1.0,
        sky: float = 1.0,
        airmass: float = 1.2,
        exposure_s: float = 60.0,
        offset: int = 10,
        judge: bool = True,
    ) -> FrameRecord:
        """Write one more picture and judge the night.

        Parameters
        ----------
        light : `float`
            Share of the stars' usual light that reaches the camera.
        sky : `float`
            Sky level, as a multiple of the usual.
        airmass : `float`
            How much air the light crossed.
        exposure_s, offset : `float`, `int`
            The camera setting.
        judge : `bool`
            Whether to run the live check now.

        Returns
        -------
        frame : `FrameRecord`
            The new picture.
        """
        number = len(self.target.frames)
        generator = np.random.default_rng(100 + number)
        image = generator.normal(1000.0 * sky, 10.0 * np.sqrt(sky), (SIZE_PX, SIZE_PX))
        rows, columns = np.mgrid[-6:7, -6:7]
        for (y, x), peak in zip(self.places, self.peaks, strict=True):
            top, left = round(y), round(x)
            shape = np.exp(-((rows + top - y) ** 2 + (columns + left - x) ** 2) / (2 * 1.5**2))
            image[top - 6 : top + 7, left - 6 : left + 7] += light * peak * shape
        path = self.folder / f"f{number:02d}.fits"
        fits.writeto(path, image.astype(np.float32))
        frame = make_frame(
            str(path),
            camera="cam",
            exposure_s=exposure_s,
            filter="L",
            gain=0,
            offset=offset,
            pixel_scale_arcsec=2.0,
            airmass=airmass,
            started_at=START + 70.0 * number,
        )
        self.target.frames = [*self.target.frames, frame]
        if judge:
            live_check.judge_new_frames(
                self.target, [self.target.frames[-1]], clock=lambda: START + 70.0 * number
            )
        return self.target.frames[-1]

    def words(self) -> list[str | None]:
        """Give each picture's word, oldest first.

        Returns
        -------
        words : `list` [`str` or `None`]
            ``quality.verdict`` of every picture.
        """
        return [frame.quality.verdict for frame in self.target.frames]


@pytest.fixture
def sky(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Sky:
    """Give an empty night with its own store of measurements.

    Returns
    -------
    sky : `_Sky`
        The night.
    """
    store = FrameCheckStore(str(tmp_path / "frame_checks.db"))
    monkeypatch.setattr(kept_frame_checks, "frame_check_store", lambda: store)
    return _Sky(tmp_path)


def test_thin_cloud_with_sharp_stars_is_clouded(sky: _Sky) -> None:
    """Every star is still found, so only its light shows the cloud."""
    for _ in range(6):
        sky.add()

    cloudy = sky.add(light=0.5, sky=1.4)
    haze = sky.add(light=0.85, sky=1.1)

    assert cloudy.quality.verdict == "clouded"
    assert haze.quality.verdict == "good"
    assert sky.words()[:6] == ["good"] * 6


def test_a_setting_target_is_not_clouded(sky: _Sky) -> None:
    """The light a lower target loses to the air is allowed for."""
    for airmass in (1.0, 1.0, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0):
        sky.add(light=10 ** (-0.4 * 0.2 * (airmass - 1.0)), airmass=airmass)

    assert sky.words() == ["good"] * 8


def test_first_pictures_say_nothing_and_change_when_clearer_ones_come(sky: _Sky) -> None:
    """A night that starts in cloud is judged again when the sky clears."""
    for _ in range(4):
        sky.add(light=0.4)
    assert sky.words() == [None] * 4

    sky.add(light=0.4)
    assert sky.words() == ["good"] * 5

    for _ in range(3):
        sky.add()

    assert sky.words() == ["clouded"] * 5 + ["good"] * 3


def test_one_unusually_bright_picture_clouds_no_other(sky: _Sky) -> None:
    """The full light is the middle of the best three."""
    for _ in range(6):
        sky.add()

    sky.add(light=1.8)

    assert sky.words() == ["good"] * 7


def test_another_exposure_or_offset_is_compared_apart(sky: _Sky) -> None:
    """Half the exposure gives half the light, which is no cloud."""
    for _ in range(6):
        sky.add()
    for _ in range(6):
        sky.add(light=0.5, exposure_s=30.0)
    for _ in range(6):
        sky.add(light=0.5, offset=0)

    assert sky.words() == ["good"] * 18


def test_the_stacker_sets_the_same_picture_aside(sky: _Sky) -> None:
    """The live check and the stacker use one rule."""
    for _ in range(9):
        sky.add(judge=False)
    cloudy = sky.add(light=0.5, sky=1.4, judge=False)

    report = find_frames_to_set_aside(sky.target.frames)

    assert [decision.path for decision in report.moved] == [cloudy.path]
    assert report.moved[0].kind == "clouded"
    assert [finding.rule for finding in report.moved[0].findings] == ["dim_stars"]
    assert "give 50% of their light" in report.moved[0].reason


def test_too_few_shared_stars_say_nothing() -> None:
    """A picture whose stars cannot be matched gets no share."""
    stars = np.column_stack([np.arange(10.0), np.arange(10.0), np.ones((10, 2)), np.full(10, 100.0)])
    measurements = [{"_stars": stars, "star_count": 10, "width_px": 100, "height_px": 100}] * 6

    assert star_light.measure_star_light(measurements, minimum_frames=5) == [None] * 6
