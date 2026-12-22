"""Tests for the lists of excluded frames.

They use real files in a temporary library and a stub configuration, with
the frame measurement replaced so no star finding runs.
"""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from astrometricslib.api.quality import QualityRecords
from astrometricslib.foundation.enums import FilterType
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.target import FrameCapture, FrameRecord, Target
from astrometricslib.pipelines.shared.set_aside_path import SET_ASIDE_FOLDER_NAME
from astrometricslib.pipelines.stacking.pre_processing import frame_set_aside
from astrometricslib.pipelines.stacking.pre_processing.frame_set_aside import (
    MANIFEST_FILE_NAME,
    list_set_aside_frames,
)

FINDER = "astrometricslib.pipelines.stacking.pre_processing.frame_set_aside.find_frames_to_set_aside"


@pytest.fixture
def quality(tmp_path: Path) -> QualityRecords:
    """Make the quality API whose frames folder is under a temporary folder.

    Returns
    -------
    quality : `QualityRecords`
        The quality API on a stub configuration.
    """
    configuration = SimpleNamespace(
        get_frames_path=lambda: tmp_path / "frames", get_set_aside_bad_frames_enabled=lambda: True
    )
    return QualityRecords(configuration, None, targets=MagicMock())


def camera_folder(tmp_path: Path) -> Path:
    """Give the folder a target's lights are stored in.

    Returns
    -------
    folder : `pathlib.Path`
        The folder, created.
    """
    folder = tmp_path / "frames" / "lights" / "M 1" / "Scope" / "Camera"
    folder.mkdir(parents=True)
    return folder


def make_target(folder: Path, count: int, role: str = "LIGHT") -> Target:
    """Make a target with frame records whose files exist.

    Returns
    -------
    target : `Target`
        A target with `count` luminance frames, 120 s apart.
    """
    frames = []
    for index in range(count):
        path = folder / f"frame_{index:03d}.fits"
        path.write_bytes(b"x")
        frames.append(
            FrameRecord(
                path=str(path),
                capture=FrameCapture(
                    filter=FilterType.L,
                    camera="ZWO ASI 533MM Pro",
                    exposure_s=120.0,
                    started_at=float(index) * 120.0,
                ),
            )
        )
    return Target(id="M 1", frames=frames)


def fake_measurement(star_counts: dict[str, int]) -> object:
    """Build a stand-in for the frame measurement.

    Returns
    -------
    measure : `Callable`
        Gives each file the star count in `star_counts`, or 3000.
    """

    def measure(path: str) -> dict[str, object]:
        """Measure one file with a made-up result.

        A frame with few stars gets a bright sky, as cloud would give.

        Returns
        -------
        measurement : `dict`
            The made-up star count, roundness and sky level.
        """
        stars = star_counts.get(Path(path).name, 3000)
        return {"star_count": stars, "roundness": 0.9, "sky_median_adu": 7000.0 if stars < 1000 else 5000.0}

    return measure


def with_measurement(star_counts: dict[str, int]) -> object:
    """Build a stand-in for the finder that measures with made-up results.

    The finder binds its default measurement when the module loads, so a
    test cannot swap that default. This hands the finder the made-up one.

    Returns
    -------
    finder : `Callable`
        Runs the real finder on the frames with `fake_measurement`.
    """
    real_finder = frame_set_aside.find_frames_to_set_aside

    def finder(frames: list[FrameRecord], target_id: str | None = None) -> object:
        """Find the frames to move, using the made-up measurements.

        Returns
        -------
        report : `SetAsideReport`
            What the real finder decided.
        """
        return real_finder(frames, fake_measurement(star_counts), target_id=target_id)

    return finder


def write_manifest(folder: Path, entries: list[dict[str, object]]) -> Path:
    """Write an `_excluded` folder with a manifest and the moved files.

    Returns
    -------
    set_aside_folder : `pathlib.Path`
        The `_excluded` folder.
    """
    set_aside_folder = folder / SET_ASIDE_FOLDER_NAME
    set_aside_folder.mkdir()
    for entry in entries:
        (set_aside_folder / str(entry["file"])).write_bytes(b"x")
    (set_aside_folder / MANIFEST_FILE_NAME).write_text(json.dumps(entries))
    return set_aside_folder


def manifest_entry(folder: Path, name: str) -> dict[str, object]:
    """Make one manifest entry for a frame moved out of `folder`.

    Returns
    -------
    entry : `dict`
        The entry, as the set-aside step writes it.
    """
    return {
        "file": name,
        "original_path": str(folder / name),
        "kind": "clouded",
        "reason": "203 stars against a typical 3348",
        "star_count": 203,
        "typical_star_count": 3348.0,
        "roundness": 0.88,
        "sky_median_adu": 5000.0,
        "moved_at": "2026-10-03T08:00:00+00:00",
    }


def test_list_reads_the_manifests(tmp_path: Path) -> None:
    """Listed frames carry the manifest's measurements and their folder."""
    folder = camera_folder(tmp_path)
    set_aside_folder = write_manifest(folder, [manifest_entry(folder, "frame_003.fits")])

    frames = list_set_aside_frames(str(tmp_path / "frames"), "M 1")

    assert [frame.file for frame in frames] == ["frame_003.fits"]
    assert frames[0].star_count == 203
    assert frames[0].moved_at == "2026-10-03T08:00:00+00:00"
    assert frames[0].folder == str(set_aside_folder)


def test_list_is_empty_for_a_target_with_nothing_set_aside(tmp_path: Path) -> None:
    """A target with no `_excluded` folder lists nothing."""
    camera_folder(tmp_path)

    assert list_set_aside_frames(str(tmp_path / "frames"), "M 1") == []


def test_a_stray_excluded_folder_without_a_manifest_is_not_listed(tmp_path: Path) -> None:
    """Only `_excluded` folders that hold a manifest count."""
    (camera_folder(tmp_path) / SET_ASIDE_FOLDER_NAME).mkdir()

    assert list_set_aside_frames(str(tmp_path / "frames"), "M 1") == []


def test_frame_quality_has_no_set_aside_preview(quality: QualityRecords, tmp_path: Path) -> None:
    """The frame check has no preview part; the stack prediction is the one."""
    folder = camera_folder(tmp_path)
    target = make_target(folder, 12)

    with pytest.raises(InvalidArgumentError, match="Unknown include section"):
        quality.frames.measure(target.frames, include=["set_aside_preview"])


def test_target_folder_names_cover_the_spellings_a_folder_may_have() -> None:
    """A folder named with underscores or no spaces still matches."""
    assert frame_set_aside.target_folder_names("M 52") == ["M 52", "M_52", "M52"]
