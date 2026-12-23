"""Purpose: Unit tests for gathering the capture analysis's inputs.

Description: Verifies which frames belong to the equipment in use, how a
frame's stored star width is joined to it (and that a width of an unknown
definition version is not used), how Ekos captures are classified,
and that the per-night baseline uses only earlier nights of the same
equipment.
"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import AppConfiguration, FrameRecord
from astrometricslib.arguments import observing_night_id
from astrometricslib.models.test.frame_support import make_frame as make_record
from wayfindinglib.analytics.capture_history import (
    capture_kind,
    collect_capture_baseline_values,
    collect_capture_frames,
    frames_by_night,
    night_captures,
    usable_star_frames,
)
from wayfindinglib.analytics.test.frame_measurement_helpers import FakeAstrometrics
from wayfindinglib.models.session.capture_frame import CaptureFrame
from wayfindinglib.models.session.ekos_session import EkosCapture, EkosSessionContext

_NIGHT_ONE = 1790217108.0
"""2026-09-23 20:31:48 MDT, as seconds since the epoch."""


@pytest.fixture
def camera_profile_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shipped_camera_sections: str
) -> Any:
    """Build a config holding the shipped camera profiles.

    Returns
    -------
    config : `AppConfiguration`
        A configuration with every shipped camera profile.
    """
    config_path = tmp_path / "astrometrics.config.toml"
    config_path.write_text(shipped_camera_sections, encoding="utf-8")
    monkeypatch.setattr(AppConfiguration, "_find_config_file", lambda self: config_path)
    return AppConfiguration()


@pytest.fixture
def make_frame() -> Any:
    """Return a function that builds one light frame.

    Returns
    -------
    make : `Callable`
        Builds a 30 second imaging frame `index` minutes into the night with
        a 5.5 arcsec star; any field can be overridden.
    """

    def make(index: int = 0, **overrides: Any) -> CaptureFrame:
        """Build the frame.

        Returns
        -------
        frame : `CaptureFrame`
            The frame.
        """
        fields: dict[str, Any] = {
            "path": f"/frames/Target_Light_{index:03d}.fits",
            "target_id": "Target",
            "timestamp": _NIGHT_ONE + 60.0 * index,
            "exposure_s": 30.0,
            "is_spectral": False,
            "star_width_arcsec": 5.5,
        }
        fields.update(overrides)
        return CaptureFrame(**fields)

    return make


def _library_frame(**overrides: Any) -> FrameRecord:
    """Build a frame record as the science library holds it.

    Returns
    -------
    frame : `FrameRecord`
        A 60 second light frame of this observatory's equipment.
    """
    fields: dict[str, Any] = {
        "path": "/lib/lights/Target/Apertura/ASI/Target_Light_001.fits",
        "started_at": _NIGHT_ONE,
        "exposure_s": 60.0,
        "filter": "Luminance",
        "camera": "ZWO ASI 533MM Pro",
        "configuration_id": "Apertura 75Q",
        "sensor_temperature_c": -10.0,
        "altitude_deg": 45.0,
        "azimuth_deg": 120.0,
        "pier_side": "East",
        "pixel_scale_arcsec": 2.0,
        "binning": 1,
    }
    fields.update(overrides)
    return make_record(**fields)


def _astrometrics(
    frames: list[SimpleNamespace],
    width_arcsec: float | None = 5.0,
    camera_config: Any = None,
) -> FakeAstrometrics:
    """Build a science-library stand-in holding one target.

    Every frame has the stored star width `width_arcsec`.

    Returns
    -------
    astrometrics : `FakeAstrometrics`
        Offers ``targets.query()`` and
        ``quality.records.query``.
    """
    return FakeAstrometrics(
        frames, {frame.path: width_arcsec for frame in frames}, camera_config=camera_config
    )


@pytest.mark.parametrize(
    ("width", "version", "expected"),
    [(5.0, 2, (5.0, 2)), (5.0, 1, (5.0, 1)), (0.0, 2, (None, None)), (None, 2, (None, None))],
)
def test_the_star_width_is_the_stored_one_with_its_definition(
    camera_profile_config: Any, width: float | None, version: int, expected: tuple[float | None, int | None]
) -> None:
    """A width of zero, or none, is no measurement."""
    astrometrics = _astrometrics([_library_frame()], width, camera_config=camera_profile_config)
    for row in astrometrics.rows:
        row.definition_version = version

    (frame,) = collect_capture_frames(astrometrics, "Apertura 75Q", "ZWO ASI 533MM Pro")

    assert (frame.star_width_arcsec, frame.star_definition_version) == expected
    assert frame.exposure_s == pytest.approx(60.0)
    assert frame.target_id == "Target"
    assert not frame.is_spectral


def test_a_width_of_an_unknown_definition_is_not_used(camera_profile_config: Any) -> None:
    """A later way of measuring is not mixed with the known ones."""
    astrometrics = _astrometrics([_library_frame()], camera_config=camera_profile_config)
    astrometrics.rows[0].definition_version = 99

    (frame,) = collect_capture_frames(astrometrics, "Apertura 75Q", "ZWO ASI 533MM Pro")

    assert frame.star_width_arcsec is None


def test_frames_of_other_equipment_are_left_out(camera_profile_config: Any) -> None:
    """Verify only the equipment in use contributes frames."""
    frames = [
        _library_frame(),
        _library_frame(camera="Nikon DSLR DSC D5300", path="/lib/lights/Target/x/n1.fits"),
        _library_frame(configuration_id="Nikkor 300mm", path="/lib/lights/Target/x/n2.fits"),
    ]

    result = collect_capture_frames(
        _astrometrics(frames, camera_config=camera_profile_config), "Apertura 75Q", "ZWO ASI 533MM Pro"
    )

    assert len(result) == 1


def test_a_cameras_other_spellings_are_accepted(camera_profile_config: Any) -> None:
    """Verify the FITS header's spelling of the camera still matches."""
    result = collect_capture_frames(
        _astrometrics([_library_frame(camera="ZWO CCD ASI533MM Pro")], camera_config=camera_profile_config),
        "Apertura 75Q",
        "ZWO ASI 533MM Pro",
    )

    assert len(result) == 1


def test_calibration_frames_and_frames_with_no_time_are_left_out(camera_profile_config: Any) -> None:
    """Verify only light frames with a capture time are collected."""
    frames = [
        _library_frame(),
        _library_frame(started_at=None, path="/lib/lights/Target/x/t.fits"),
    ]

    result = collect_capture_frames(
        _astrometrics(frames, camera_config=camera_profile_config), "Apertura 75Q", "ZWO ASI 533MM Pro"
    )

    assert len(result) == 1


def test_post_processing_output_recorded_as_a_light_frame_is_left_out(camera_profile_config: Any) -> None:
    """Verify a stacked image stored among the lights is not a capture."""
    frames = [
        _library_frame(),
        _library_frame(path="/library/NGC_2403/NGC_2403_Processed.fits", exposure_s=13740.0),
    ]

    result = collect_capture_frames(
        _astrometrics(frames, camera_config=camera_profile_config), "Apertura 75Q", "ZWO ASI 533MM Pro"
    )

    assert [frame.exposure_s for frame in result] == [60.0]


def test_frames_come_back_oldest_first(camera_profile_config: Any) -> None:
    """Verify the frames are ordered by capture time."""
    frames = [
        _library_frame(started_at=_NIGHT_ONE + 100.0, path="/lib/lights/Target/x/a.fits"),
        _library_frame(started_at=_NIGHT_ONE),
    ]

    result = collect_capture_frames(
        _astrometrics(frames, camera_config=camera_profile_config), "Apertura 75Q", "ZWO ASI 533MM Pro"
    )

    assert [frame.timestamp for frame in result] == [_NIGHT_ONE, _NIGHT_ONE + 100.0]


def test_frames_are_grouped_by_observing_night(make_frame: Any) -> None:
    """Verify a frame after midnight belongs to the night before it."""
    before_midnight = make_frame(0, timestamp=_NIGHT_ONE)
    after_midnight = make_frame(1, timestamp=_NIGHT_ONE + 5 * 3600.0)
    next_evening = make_frame(2, timestamp=_NIGHT_ONE + 86400.0)

    grouped = frames_by_night([before_midnight, after_midnight, next_evening])

    assert len(grouped[observing_night_id(_NIGHT_ONE)]) == 2
    assert len(grouped[observing_night_id(_NIGHT_ONE + 86400.0)]) == 1


def test_usable_star_frames_drop_short_spectral_and_unmeasured_frames(make_frame: Any) -> None:
    """Verify only long imaging frames with a star width qualify."""
    frames = [
        make_frame(0),
        make_frame(1, exposure_s=2.0),
        make_frame(2, is_spectral=True),
        make_frame(3, star_width_arcsec=None),
    ]

    assert len(usable_star_frames(frames, 10.0)) == 1


def test_ekos_captures_are_classified_by_their_saved_folder() -> None:
    """Verify the saved path tells light, calibration and unknown apart."""
    paths = {
        "/home/stellarmate/Pictures/Altair/Light/Altair_Light_001.fits": "light",
        "/home/stellarmate/Pictures/Dark/Dark_001.fits": "calibration",
        "/home/stellarmate/Pictures/Bias/Bias_001.fits": "calibration",
        "/home/stellarmate/Pictures/Polaris/Flat/Luminance/x.fits": "calibration",
        "": "unknown",
    }

    for path, expected in paths.items():
        capture = EkosCapture(completed_at=1.0, exposure_s=1.0, filter_name="", file_path=path)
        assert capture_kind(capture) == expected


def test_a_nights_captures_and_aborts_are_summed_across_sessions() -> None:
    """Verify two Ekos sessions on one night are combined."""
    capture = EkosCapture(completed_at=1.0, exposure_s=1.0, filter_name="")
    from wayfindinglib.models.session.ekos_session import EkosAbortedCapture

    first = EkosSessionContext(
        id="a",
        session_id="2026-09-23",
        started_at=0.0,
        ended_at=1.0,
        captures=[capture],
        aborted_captures=[EkosAbortedCapture(timestamp=1.0, exposure_s=30.0)],
    )
    second = EkosSessionContext(
        id="b", session_id="2026-09-23", started_at=2.0, ended_at=3.0, captures=[capture, capture]
    )
    other = EkosSessionContext(id="c", session_id="2026-09-24", started_at=0.0, ended_at=1.0)

    captures, aborted, has_record = night_captures([first, second, other], "2026-09-23")

    assert (len(captures), aborted, has_record) == (3, 1, True)
    assert night_captures([other], "2026-01-01") == ([], 0, False)


def _night_of_frames(make_frame: Any, day: int, count: int = 12, **overrides: Any) -> list:
    """Build a night of imaging frames `day` days after the first night.

    Returns
    -------
    frames : `list` [`CaptureFrame`]
        The night's frames.
    """
    start = _NIGHT_ONE + day * 86400.0
    return [make_frame(index, timestamp=start + 60.0 * index, **overrides) for index in range(count)]


def _context(day: int, captures: int, aborted: int) -> EkosSessionContext:
    """Build an Ekos session record for a night.

    Returns
    -------
    context : `EkosSessionContext`
        A session with the given numbers of finished and cancelled exposures.
    """
    from wayfindinglib.models.session.ekos_session import EkosAbortedCapture

    start = _NIGHT_ONE + day * 86400.0
    return EkosSessionContext(
        id=f"session-{day}",
        session_id=observing_night_id(start),
        started_at=start,
        ended_at=start + 7200.0,
        captures=[
            EkosCapture(completed_at=start + index, exposure_s=1.0, filter_name="")
            for index in range(captures)
        ],
        aborted_captures=[
            EkosAbortedCapture(timestamp=start + index, exposure_s=30.0) for index in range(aborted)
        ],
    )


def test_baseline_counts_only_nights_with_frames_from_this_equipment(make_frame: Any) -> None:
    """Verify an Ekos session of other equipment adds no history."""
    frames = _night_of_frames(make_frame, 0)
    contexts = [_context(0, captures=40, aborted=2), _context(5, captures=40, aborted=30)]

    baseline = collect_capture_baseline_values(frames, contexts)

    assert baseline["capture_abort_fraction"] == [pytest.approx(2 / 42)]


def test_baseline_has_one_abort_share_per_qualifying_earlier_night(make_frame: Any) -> None:
    """The judged night, later ones and small ones do not count."""
    frames, contexts = [], []
    for day in range(4):
        frames += _night_of_frames(make_frame, day, count=9 if day == 1 else 12)
        contexts.append(_context(day, captures=40, aborted=day * 2))
    judged = observing_night_id(_NIGHT_ONE + 3 * 86400.0)

    baseline = collect_capture_baseline_values(frames, contexts, before_night=judged)

    assert baseline["capture_abort_fraction"] == pytest.approx([0.0, 4 / 44])
    assert collect_capture_baseline_values(
        _night_of_frames(make_frame, 0), [_context(0, captures=5, aborted=1)]
    ) == {"capture_abort_fraction": []}
