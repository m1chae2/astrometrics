"""Purpose: End-to-end tests for the session-quality analysis on the facade.

Description: Runs the guiding analysis behind `observatory.performance.get`
(`night_analysis.guiding_night_analysis`) against
a real isolated configuration, a real Butler and a real log database filled
with synthetic nights. The main thing verified is that a night is judged only
against the equipment's earlier nights, never against itself.
"""

from datetime import UTC, datetime

import pytest

from wayfindinglib.api.observatory import Observatory
from wayfindinglib.api.test.guiding_night_helpers import (
    FIRST_NIGHT,
    record_good_history,
    record_guiding_night,
)
from wayfindinglib.models.quality.statements import StatementKind
from wayfindinglib.observatory.performance.nights import night_analysis
from wayfindinglib.observatory.performance.nights.performance_envelope_tasks import get_performance_envelope


def test_an_unknown_night_gives_none(observatory: Observatory) -> None:
    """Verify a night with nothing recorded is not invented."""
    assert night_analysis.guiding_night_analysis(observatory._context, "1999-01-01") is None


def test_a_good_night_after_arecord_good_history_is_not_flagged(observatory: Observatory) -> None:
    """Verify an ordinary night passes every check."""
    record_good_history(observatory)
    night = record_guiding_night(observatory, 6, snr=300.0, sigma=1.0)

    analysis = night_analysis.guiding_night_analysis(observatory._context, night)

    assert analysis.input_quality.limits_equipment_match == "exact"
    assert [r.rule for r in analysis.recommendations if r.kind == StatementKind.WARNING] == []
    assert analysis.input_quality.has_low_signal is False


def test_a_weak_lossy_night_is_flagged_against_the_earlier_nights(observatory: Observatory) -> None:
    """Verify the equipment's own history decides what is unusual."""
    record_good_history(observatory)
    night = record_guiding_night(observatory, 6, snr=30.0, lost=200)

    analysis = night_analysis.guiding_night_analysis(observatory._context, night)

    assert "check_guide_signal" in [
        r.rule for r in analysis.recommendations if r.kind == StatementKind.WARNING
    ]
    assert analysis.input_quality.has_low_signal is True
    assert analysis.input_quality.has_high_loss is True


def test_a_bad_night_is_not_judged_against_itself(observatory: Observatory) -> None:
    """Verify the history behind a night's limits stops before that night.

    Regression test, found on real data: the baseline used every recorded
    night, including the one being judged and the bad nights after it. A bad
    night therefore raised the limit it was compared with, and several nights
    that were plainly poor (9% of frames lost, weak guide star) passed.
    """
    record_good_history(observatory)
    night = record_guiding_night(observatory, 6, snr=30.0, lost=200)
    record_guiding_night(observatory, 7, snr=25.0, lost=180)
    record_guiding_night(observatory, 8, snr=28.0, lost=220)

    analysis = night_analysis.guiding_night_analysis(observatory._context, night)
    envelope_before = get_performance_envelope(
        observatory._context, until=datetime.fromtimestamp(FIRST_NIGHT + 6 * 86400.0, UTC)
    )
    envelope_with_everything = get_performance_envelope(observatory._context)

    assert [r.rule for r in analysis.recommendations if r.kind == StatementKind.WARNING] != []
    assert envelope_before.thresholds["guide_snr_low_limit"].sample_count == 6
    assert envelope_with_everything.thresholds["guide_snr_low_limit"].sample_count == 9
    assert envelope_with_everything.value("guide_snr_low_limit") < envelope_before.value(
        "guide_snr_low_limit"
    )


def test_a_night_with_too_little_history_gets_numbers_but_no_baseline_verdict(
    observatory: Observatory,
) -> None:
    """Verify new equipment is not judged by a history it lacks."""
    record_guiding_night(observatory, 0)
    night = record_guiding_night(observatory, 1, snr=30.0, lost=200)

    analysis = night_analysis.guiding_night_analysis(observatory._context, night)

    assert analysis.input_quality.median_snr == pytest.approx(30.0)
    assert analysis.input_quality.has_low_signal is None
    assert analysis.input_quality.has_high_loss is None


def test_a_night_on_other_equipment_gets_no_limits(observatory: Observatory) -> None:
    """Verify other equipment is not judged by this setup's limits."""
    other = "telescope=other|camera=other|guide_focal_mm=240|guide_scale=3.2"
    night = record_guiding_night(observatory, 0, fingerprint=other)
    _, runs = night_analysis.recorded_sessions(observatory._context)
    observatory.guiding._save_run(
        runs[0].model_copy(update={"focal_length_mm": 240.0, "pixel_scale_arcsec_per_px": 3.2})
    )

    analysis = night_analysis.guiding_night_analysis(observatory._context, night)

    assert analysis.input_quality.limits_equipment_match == "none"
    assert analysis.input_quality.has_low_signal is None
    assert analysis.performance.rms_per_axis_arcsec is not None


def test_estimated_samples_never_reach_the_analysis(observatory: Observatory) -> None:
    """Verify fabricated pulse-derived samples never change an analysis."""
    night = record_guiding_night(observatory, 0)
    start = FIRST_NIGHT
    observatory._context.records.replace_guiding_samples([
        {
            "timestamp": start + 60.0 + index,
            "dra": 50.0,
            "ddec": 50.0,
            "snr": 22.0,
            "source": "indi_pulse_estimate",
        }
        for index in range(800)
    ])

    analysis = night_analysis.guiding_night_analysis(observatory._context, night)

    assert analysis.input_quality.samples_analyzed == 400


def test_the_analysis_is_not_stored(observatory: Observatory) -> None:
    """Verify analysing a night writes nothing, so nothing can go stale."""
    night = record_guiding_night(observatory, 0)
    before = {
        name: len(observatory._context.butler.get_all(name))
        for name in ("ekos_session_context", "guiding_run")
    }
    samples_before = len(observatory._context.records.get_guiding_samples(limit=100000))

    night_analysis.guiding_night_analysis(observatory._context, night)

    after = {
        name: len(observatory._context.butler.get_all(name))
        for name in ("ekos_session_context", "guiding_run")
    }
    assert after == before
    assert len(observatory._context.records.get_guiding_samples(limit=100000)) == samples_before
