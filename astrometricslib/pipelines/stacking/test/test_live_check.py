"""Purpose: Test the word each new picture gets, and the drift of a night."""

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from astrometricslib._internal.drivers.frame_check_store import FrameCheckStore
from astrometricslib.models.target import STAR_WIDTH_METHOD, FrameRecord, Target
from astrometricslib.pipelines.shared.quality import kept_frame_checks
from astrometricslib.pipelines.shared.quality.kept_frame_checks import kept_raw_frame_measurement
from astrometricslib.pipelines.shared.quality.saturation import resolve_saturation_threshold
from astrometricslib.pipelines.stacking import live_check

START = 1_800_000_000.0


class _Night:
    """A session of pictures with a star field that can be moved."""

    def __init__(self, folder: Path) -> None:
        """Start with no picture."""
        self.folder = folder
        self.target = Target(id="M 81")
        self.stars: dict[str, int] = {}
        self.shift: dict[str, float] = {}
        self.read: list[str] = []
        generator = np.random.default_rng(1)
        self.field = np.column_stack([
            generator.uniform(100, 900, 60),
            generator.uniform(100, 900, 60),
            generator.uniform(100, 1000, 60),
        ])

    def add(self, stars: int = 200, shift_px: float = 0.0, pier: str = "West") -> FrameRecord:
        """Take one more picture and judge it.

        Returns
        -------
        frame : `FrameRecord`
            The new picture.
        """
        number = len(self.target.frames)
        path = self.folder / f"f{number:02d}.fits"
        path.write_bytes(b"x")
        frame = FrameRecord(
            path=str(path),
            capture={
                "camera": "cam",
                "exposure_s": 60.0,
                "filter": "L",
                "gain": 0,
                "pixel_scale_arcsec": 2.0,
                "started_at": START + 70.0 * number,
            },
            pointing={"pier_side": pier},
        )
        frame.quality.star_width_px = 3.0
        frame.quality.star_roundness = 0.95
        frame.quality._star_width_method = STAR_WIDTH_METHOD
        self.target.frames = [*self.target.frames, frame]
        self.stars[str(path)], self.shift[str(path)] = stars, shift_px
        live_check.judge_new_frames(
            self.target, [self.target.frames[-1]], self.kept_measure, lambda: START + 70.0 * number
        )
        return self.target.frames[-1]

    def kept_measure(self, path: str) -> dict[str, Any]:
        """Read a frame once, as the app does.

        Returns
        -------
        measurement : `dict`
            What is kept of it.
        """
        return kept_raw_frame_measurement(path, self.measure)

    def measure(self, path: str) -> dict[str, Any]:
        """Stand in for the reading of a frame's pixels.

        Returns
        -------
        measurement : `dict`
            The parts the check uses.
        """
        self.read.append(path)
        return {
            "star_count": self.stars[path],
            "sky_median_adu": 1000.0,
            "bright_star_flux_adu": 5000.0,
            "width_px": 1000,
            "height_px": 1000,
            "colour_camera": False,
            "sky_grid_adu": None,
            "saturation_threshold_adu": float(resolve_saturation_threshold(None)[0]),
            "_stars": self.field + np.array([self.shift[path], 0.0, 0.0]),
        }


@pytest.fixture
def night(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Night:
    """Give an empty night with its own store of measurements.

    Returns
    -------
    night : `_Night`
        The night.
    """
    store = FrameCheckStore(str(tmp_path / "frame_checks.db"))
    monkeypatch.setattr(kept_frame_checks, "frame_check_store", lambda: store)
    return _Night(tmp_path)


def test_nothing_is_said_before_five_pictures_and_each_is_read_once(night: _Night) -> None:
    """Older pictures are judged when the fifth arrives."""
    for _ in range(4):
        night.add()
    assert {frame.quality.verdict for frame in night.target.frames} == {None}

    night.add()

    assert {frame.quality.verdict for frame in night.target.frames} == {"good"}
    assert len(night.read) == 5


def test_a_picture_with_few_stars_is_clouded_and_nothing_is_excluded(night: _Night) -> None:
    """Also under a normal sky."""
    for _ in range(6):
        night.add()

    frame = night.add(stars=20)

    assert frame.quality.verdict == "clouded"
    assert frame.exclusion is None


def test_a_steady_movement_is_drifting(night: _Night) -> None:
    """Five pictures one way, more than 8 arcseconds each."""
    for step in range(7):
        frame = night.add(shift_px=6.0 * step)

    assert (frame.quality.verdict, frame.quality.drift_px) == ("drifting", pytest.approx(36.0, abs=1.0))


def test_dithering_is_not_drifting(night: _Night) -> None:
    """A movement to and fro."""
    for step in range(8):
        frame = night.add(shift_px=6.0 * (step % 2))

    assert frame.quality.verdict == "good"


def test_a_flip_of_the_mount_starts_the_drift_anew(night: _Night) -> None:
    """The change of pier side is not a movement."""
    for step in range(6):
        night.add(shift_px=6.0 * step)

    frame = night.add(shift_px=100.0, pier="East")

    assert (frame.quality.verdict, frame.quality.drift_px) == ("good", 0.0)


def test_a_restart_reads_no_picture_again(night: _Night) -> None:
    """Nothing about a session is held in memory between checks."""
    for _ in range(7):
        night.add()

    assert len(night.read) == 7
