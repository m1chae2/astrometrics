"""Purpose: End-to-end tests for the capture analysis on the facade.

Description: Runs `night_analysis.capture_night_analysis`, which gives
`observatory.performance` the lost time and the camera's findings, against
a real isolated configuration, a real Butler and a real log database. The
science library's frame records are replaced by synthetic light frames, so the
tests state only what makes a night different. It also checks that the limits
of a night come only from the equipment's earlier nights.
"""

from datetime import UTC, datetime

from wayfindinglib.api.observatory import Observatory
from wayfindinglib.api.test.capture_night_helpers import (
    Library,
    add_frames,
    record_ekos_captures,
    record_good_history,
)
from wayfindinglib.api.test.guiding_night_helpers import FIRST_NIGHT, record_guiding_night
from wayfindinglib.tasks.control_tasks import night_analysis
from wayfindinglib.tasks.control_tasks.performance_envelope_tasks import get_performance_envelope


def test_an_unknown_night_gives_none(observatory: Observatory, library: Library) -> None:
    """Verify a night with nothing recorded is not invented."""
    assert night_analysis.capture_night_analysis(observatory._context, "1999-01-01") is None


def test_an_ordinary_night_after_arecord_good_history_is_not_flagged(
    observatory: Observatory, library: Library
) -> None:
    """Verify an ordinary night passes every check."""
    record_good_history(observatory, library)
    record_guiding_night(observatory, 6)
    night = add_frames(library, 6)
    record_ekos_captures(observatory, 6, 30)

    analysis = night_analysis.capture_night_analysis(observatory._context, night)

    assert analysis.input_quality.limits_equipment_match == "exact"
    assert analysis.input_quality.captures_without_frame == 0
    assert analysis.performance.duty_cycle is not None
    assert analysis.recommendations == []


def test_the_limits_of_a_night_come_from_earlier_nights(observatory: Observatory, library: Library) -> None:
    """Verify the history behind a night's limits stops before that night.

    Later soft nights would otherwise raise the limit a soft night is
    compared with, and it would pass.
    """
    record_good_history(observatory, library)
    for day in (6, 7, 8):
        record_guiding_night(observatory, day)
    add_frames(library, 6, star_width_arcsec=12.0)
    add_frames(library, 7, star_width_arcsec=12.0)
    add_frames(library, 8, star_width_arcsec=12.0)

    with_everything = get_performance_envelope(observatory._context)
    before = get_performance_envelope(
        observatory._context, until=datetime.fromtimestamp(FIRST_NIGHT + 6 * 86400.0, UTC)
    )

    assert before.thresholds["night_star_width_high_limit"].sample_count == 6
    assert with_everything.thresholds["night_star_width_high_limit"].sample_count == 9
    assert with_everything.value("night_star_width_high_limit") > before.value("night_star_width_high_limit")


def test_exposures_ekos_finished_that_are_not_in_the_library_are_reported(
    observatory: Observatory, library: Library
) -> None:
    """Verify a download gap shows when Ekos is compared with the library."""
    record_guiding_night(observatory, 0)
    night = add_frames(library, 0, count=30)
    record_ekos_captures(observatory, 0, 41)

    analysis = night_analysis.capture_night_analysis(observatory._context, night)

    assert analysis.input_quality.ekos_light_captures == 41
    assert analysis.input_quality.captures_without_frame == 11
    assert "captures_not_in_library" in [r.rule for r in analysis.recommendations]
