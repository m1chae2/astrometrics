"""Purpose: Unit tests for PHD2 event parsing.

Description: Verifies parse_guide_step_event correctly maps a real
GuideStep event shape onto GuidingSample, ignores non-GuideStep events,
and applies direction-sign handling for pulse_ra/pulse_dec; verifies
to_history_entry's adapter shape. The texts of the ``Alert`` events are those
of PHD2's source.
"""

from typing import Any

import pytest

from wayfindinglib.drivers.phd2.phd2_events import (
    WARNING_KEPT_SECONDS,
    GuiderWarnings,
    GuideStateTracker,
    parse_guide_step_event,
    to_history_entry,
)
from wayfindinglib.models.session.telemetry import GuidingSample


def test_parse_guide_step_event_maps_real_event_shape() -> None:
    """Verify a realistic GuideStep event maps onto GuidingSample's fields."""
    event = {
        "Event": "GuideStep",
        "Timestamp": 1486177206.201,
        "RADistanceRaw": 0.5,
        "DECDistanceRaw": 0.25,
        "RADistanceGuide": 0.0,
        "DECDistanceGuide": 0.2,
        "RADuration": 100,
        "RADirection": "East",
        "DECDuration": 50,
        "DECDirection": "South",
        "SNR": 30.5,
    }
    guiding_sample = parse_guide_step_event(event, 6.39)
    assert guiding_sample is not None
    # The measured (raw) distance in arcseconds, not what the guide algorithm
    # chose to correct, which is 0 below the minimum move.
    assert guiding_sample.time == pytest.approx(1486177206.201)
    assert guiding_sample.dra == pytest.approx(0.5 * 6.39)
    assert guiding_sample.ddec == pytest.approx(0.25 * 6.39)
    assert guiding_sample.snr == pytest.approx(30.5)


def test_parse_guide_step_event_ignores_other_event_types() -> None:
    """Verifies non-GuideStep events return None."""
    assert parse_guide_step_event({"Event": "Settling"}, 1.0) is None
    assert parse_guide_step_event({"Event": "Version", "PHDVersion": "2.6.11"}, 1.0) is None
    assert parse_guide_step_event({}, 1.0) is None


def test_parse_guide_step_event_applies_direction_sign_to_pulses() -> None:
    """Verifies pulse_ra/pulse_dec flip sign for West/South directions."""
    east_north_event = {
        "Event": "GuideStep",
        "Timestamp": 1000.0,
        "RADistanceRaw": 0.1,
        "DECDistanceRaw": 0.1,
        "RADuration": 80,
        "RADirection": "East",
        "DECDuration": 40,
        "DECDirection": "North",
    }
    west_south_event = {
        "Event": "GuideStep",
        "Timestamp": 1000.0,
        "RADistanceRaw": 0.1,
        "DECDistanceRaw": 0.1,
        "RADuration": 80,
        "RADirection": "West",
        "DECDuration": 40,
        "DECDirection": "South",
    }
    east_north_sample = parse_guide_step_event(east_north_event, 1.0)
    west_south_sample = parse_guide_step_event(west_south_event, 1.0)

    # RADuration/DECDuration are only sign-flipped by direction, not
    # otherwise computed, so exact equality against these literals holds.
    assert east_north_sample.pulse_ra == pytest.approx(80.0)
    assert east_north_sample.pulse_dec == pytest.approx(40.0)
    assert west_south_sample.pulse_ra == pytest.approx(-80.0)
    assert west_south_sample.pulse_dec == pytest.approx(-40.0)


def test_parse_guide_step_event_without_a_measured_distance_is_no_sample() -> None:
    """A missing measurement is not taken for a perfect one."""
    event = {"Event": "GuideStep", "Timestamp": 1000.0, "RADistanceGuide": 0.7, "DECDistanceGuide": 0.4}
    assert parse_guide_step_event(event, 1.0) is None


def test_to_history_entry_matches_expected_consumer_shape() -> None:
    """Verify the adapter produces the shape the status consumers expect."""
    guiding_sample = GuidingSample(time=1000.0, dra=0.3, ddec=0.1, pulse_ra=80.0, pulse_dec=-40.0, snr=25.0)
    entry = to_history_entry(guiding_sample)
    assert entry == {
        "timestamp": 1000.0,
        "raDrift": 0.3,
        "decDrift": 0.1,
        "raPulse": 80.0,
        "decPulse": -40.0,
    }


@pytest.mark.parametrize(
    ("events", "asked_at_s", "state"),
    [
        ([("AppState", 0, "Stopped")], 1, None),
        ([("StartCalibration", 0), ("Calibrating", 5)], 8, "calibrating"),
        ([("Calibrating", 0)], 11, "lost"),
        ([("StartGuiding", 0), ("GuideStep", 2)], 3, "settling"),
        ([("StartGuiding", 0), ("GuideStep", 2), ("SettleDone", 4)], 5, "guiding"),
        ([("StartGuiding", 0), ("GuideStep", 31)], 31, "guiding"),
        ([("AppState", 0, "Guiding"), ("GuidingDithered", 5)], 6, "settling"),
        ([("AppState", 0, "Guiding"), ("StarLost", 5), ("StarLost", 14)], 16, "lost"),
        ([("AppState", 0, "Guiding"), ("StarLost", 5), ("GuideStep", 8)], 30, "guiding"),
        ([("StartGuiding", 0), ("GuidingStopped", 5)], 6, None),
    ],
)
def test_the_guider_state_follows_the_events(
    events: list[tuple[Any, ...]], asked_at_s: float, state: str | None
) -> None:
    """Calibrating, settling, guiding and a lost star are told apart."""
    tracker = GuideStateTracker()
    for name, at_s, *app_state in events:
        tracker.observe({"Event": name, "State": app_state[0] if app_state else None}, now=at_s)
    assert tracker.state(now=asked_at_s) == state


def test_two_failed_settles_in_a_row_read_as_lost() -> None:
    """One can be a gust; a success, or a new calibration, ends it."""
    tracker = GuideStateTracker()
    tracker.observe({"Event": "GuideStep"}, 0.0)
    tracker.observe({"Event": "SettleDone", "Status": 1}, 1.0)
    assert tracker.state(2.0) == "guiding"
    tracker.observe({"Event": "SettleDone", "Status": 1}, 3.0)
    assert tracker.state(4.0) == "lost"
    tracker.observe({"Event": "SettleBegin"}, 5.0)
    assert tracker.state(6.0) == "lost"
    tracker.observe({"Event": "SettleDone", "Status": 0}, 7.0)
    assert tracker.state(8.0) == "guiding"

    for moment in (9.0, 10.0):
        tracker.observe({"Event": "SettleDone", "Status": 1}, moment)
    tracker.observe({"Event": "GuidingStopped"}, 11.0)
    assert tracker.state(12.0) == "lost"
    assert tracker.state(1000.0) is None
    tracker.observe({"Event": "CalibrationComplete"}, 1001.0)
    assert tracker.state(1002.0) != "lost"


_CANNOT_RA = (
    "PHD2 is not able to make sufficient corrections in RA.  Check for cable snags, try re-doing your "
    "calibration, and check for problems with the mount mechanics."
)
_CAMERA_GONE = "INDI camera disconnected\nThe camera has been disconnected. Please resolve the problem."


def _alert(text: str, level: str = "warning") -> dict[str, Any]:
    """Make PHD2's ``Alert`` event.

    Returns
    -------
    event : `dict`
        The event.
    """
    return {"Event": "Alert", "Msg": text, "Type": level}


@pytest.mark.parametrize(
    ("text", "level", "code"),
    [
        # PHD2 sends this one as information, and it matters most.
        (_CANNOT_RA, "info", "ra_correction"),
        (
            "Even using the maximum moves, PHD2 can't properly correct for the large guide star movements "
            "in Dec. Guiding will be impaired until you can eliminate the source of these problems.",
            "info",
            "dec_correction",
        ),
        (
            "Your Max RA Duration setting is preventing PHD from making adequate corrections to keep the "
            "guide star locked.",
            "info",
            "ra_correction",
        ),
        ("RA Calibration Failed: star did not move enough", "warning", "calibration_failed"),
        (_CAMERA_GONE, "warning", "camera_lost"),
        ("INDI mount was disconnected", "warning", "mount_lost"),
        (
            "Mount guide speeds are different from those used in last calibration.  Do a new calibration",
            "warning",
            "guide_speed_changed",
        ),
        (
            "Binning or camera pixel size changed unexpectedly. You should use separate profiles for "
            "different image scales.",
            "warning",
            "pixel_size_changed",
        ),
        ("Something nobody has seen before", "error", "error"),
    ],
)
def test_a_warning_that_matters_is_kept_with_a_code(text: str, level: str, code: str) -> None:
    """The text says which it is, and an unknown error keeps its own."""
    warnings = GuiderWarnings()

    warnings.observe(_alert(text, level), now=1000.0)

    assert warnings.current(now=1000.0) == [{"code": code, "text": text, "since": 1000.0}]


@pytest.mark.parametrize(
    ("text", "level"),
    [
        ("Advisory: Calibration completed but RA/Dec axis angles are questionable", "info"),
        ("Do you want to automatically restore this calibration whenever the profile is used?", "question"),
        ("Guiding stopped: the scope started slewing.", "warning"),
        ("The image could not be saved to guide.fit", "warning"),
    ],
)
def test_other_messages_are_dropped(text: str, level: str) -> None:
    """Advice, questions and what the app itself causes."""
    warnings = GuiderWarnings()

    warnings.observe(_alert(text, level), now=1000.0)

    assert warnings.current(now=1000.0) == []


def test_a_repeated_warning_stays_one_and_keeps_its_start() -> None:
    """PHD2 repeats a lasting fault every half minute."""
    warnings = GuiderWarnings()
    for seconds in range(0, 1200, 30):
        warnings.observe(_alert(_CANNOT_RA, "info"), now=1000.0 + seconds)

    (only,) = warnings.current(now=2170.0)
    assert only["since"] == pytest.approx(1000.0)
    assert warnings.current(now=2170.0 + WARNING_KEPT_SECONDS + 1.0) == []


def test_a_warning_that_comes_back_is_a_new_one() -> None:
    """So that it is announced again."""
    warnings = GuiderWarnings()
    warnings.observe(_alert(_CANNOT_RA, "info"), now=1000.0)
    later = 1000.0 + WARNING_KEPT_SECONDS + 60.0

    warnings.observe(_alert(_CANNOT_RA, "info"), now=later)

    assert [warning["since"] for warning in warnings.current(now=later)] == [later]


@pytest.mark.parametrize(
    ("text", "event", "is_over"),
    [
        (_CANNOT_RA, {"Event": "SettleDone", "Status": 0}, True),
        (_CANNOT_RA, {"Event": "SettleDone", "Status": 1}, False),
        (_CANNOT_RA, {"Event": "GuideStep"}, False),
        (_CAMERA_GONE, {"Event": "GuideStep"}, True),
        # PHD2 connected its equipment again; nothing guides yet.
        (_CAMERA_GONE, {"Event": "ConfigurationChange"}, True),
        ("INDI mount was disconnected", {"Event": "ConfigurationChange"}, True),
        (_CANNOT_RA, {"Event": "ConfigurationChange"}, False),
        ("DEC Calibration Failed: star did not move enough", {"Event": "CalibrationComplete"}, True),
        ("DEC Calibration Failed: star did not move enough", {"Event": "StartCalibration"}, False),
        (_CANNOT_RA, {"Event": "Version"}, True),
    ],
)
def test_a_warning_ends_when_the_trouble_is_over(text: str, event: dict[str, Any], is_over: bool) -> None:
    """A new connection forgets all."""
    warnings = GuiderWarnings()
    warnings.observe(_alert(text), now=1000.0)

    warnings.observe(event, now=1010.0)

    assert (warnings.current(now=1010.0) == []) is is_over
