"""Tests for the per-target camera index used by the target list filters."""

from types import SimpleNamespace

import pytest

from astrometricslib import FrameRecord
from astrometricslib.models.test.frame_support import make_frame
from backend.services.data.target_camera_index import build_target_camera_index, camera_identity

NIKON_HEADER_NAME = "Nikon DSLR DSC D5300"


def _identity(name: str) -> str:
    """Treat the Nikon's header and config spellings as one camera.

    Returns
    -------
    identity : `str`
        The same text for every spelling of one camera.
    """
    lowered = name.lower().replace(" ", "")
    return "nikond5300" if "d5300" in lowered else lowered


def _frame(camera: str, timestamp: float | None) -> FrameRecord:
    """Build a minimal frame record.

    Returns
    -------
    frame : `FrameRecord`
        A frame with a camera and a start time.
    """
    return make_frame(camera=camera, started_at=timestamp)


def test_header_spelling_matches_configured_name() -> None:
    """A header-spelled Nikon frame counts for the configured name."""
    frames = [_frame(NIKON_HEADER_NAME, 10.0), _frame(NIKON_HEADER_NAME, 30.0)]
    target = SimpleNamespace(id="M 31", frames=frames)
    index = build_target_camera_index([target], ["Nikon D5300", "ZWO"], _identity)
    entry = index["targets"]["M 31"]
    assert entry["cameras"]["Nikon D5300"]["frame_count"] == 2
    assert entry["cameras"]["Nikon D5300"]["last_frame_time"] == pytest.approx(30.0)
    assert entry["last_frame_time"] == pytest.approx(30.0)
    assert index["cameras"] == [
        {"name": "Nikon D5300", "target_count": 1},
        {"name": "ZWO", "target_count": 0},
    ]


def test_unknown_cameras_are_ignored() -> None:
    """An unlisted camera adds a time only."""
    frames = [
        _frame("Other", 8.0),
        _frame("Unknown", None),
    ]
    target = SimpleNamespace(id="Vega", frames=frames)
    index = build_target_camera_index([target], ["ZWO"], _identity)
    entry = index["targets"]["Vega"]
    assert entry["cameras"] == {}
    assert entry["last_frame_time"] == pytest.approx(8.0)


def test_target_without_frames_has_no_time() -> None:
    """A target with no frames has no time, so it sorts last."""
    target = SimpleNamespace(id="Moon", frames=[])
    index = build_target_camera_index([target], ["ZWO"], _identity)
    assert index["targets"]["Moon"] == {"last_frame_time": None, "cameras": {}}


def test_every_spelling_of_a_camera_has_one_identity() -> None:
    """A profile's other spellings agree; an unknown camera keeps its name."""
    assert camera_identity("ZWO CCD ASI533MM Pro") == camera_identity("ZWO ASI 533MM Pro")
    assert camera_identity("No Such Camera 9000") == "nosuchcamera9000"
