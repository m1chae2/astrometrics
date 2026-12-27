"""Purpose: Unit tests for PHD2 event parsing.

Description: Verifies parse_guide_step_event correctly maps a real
GuideStep event shape onto GuidingSample, ignores non-GuideStep events,
and applies direction-sign handling for pulse_ra/pulse_dec; verifies
to_history_entry's adapter shape.
"""

from typing import Any

import pytest

from wayfindinglib.drivers.phd2.phd2_events import (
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
