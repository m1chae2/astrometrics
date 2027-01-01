"""Purpose: Tests of `observatory.performance` and of an observation's values.

Description: Records made-up nights of guiding, plate solves, Ekos sessions and
frames in a temporary library, and checks what `get`, `query` and `get_limits`
say about them, what `measure_observation` cuts out for one observation, and
that a finished night is worked out again only when its own data change.
"""

import math
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from astrometricslib import FrameRecord
from astrometricslib.arguments import observing_night_id
from astrometricslib.exceptions import InvalidArgumentError
from astrometricslib.models.test.frame_support import make_frame
from wayfindinglib.api.observatory import Observatory
from wayfindinglib.api.test.capture_night_helpers import (
    Library,
    add_frames,
    record_ekos_captures,
    record_good_history,
)
from wayfindinglib.api.test.guiding_night_helpers import FIRST_NIGHT, record_guiding_night
from wayfindinglib.drivers.control_record_store import POLAR_FROM_EKOS_ASSISTANT
from wayfindinglib.models.equipment_and_site.equipment_limits import EquipmentLimits
from wayfindinglib.models.equipment_and_site.performance_envelope import PerformanceEnvelope
from wayfindinglib.models.session.ekos_session import EkosAutofocusRun, EkosSessionContext
from wayfindinglib.models.session.equipment_performance import NightPerformance, ObservationPerformance
from wayfindinglib.observatory.performance.nights import night_analysis, performance_records
from wayfindinglib.observatory.performance.nights.performance_envelope_tasks import get_performance_envelope
from wayfindinglib.observatory.performance.nights.performance_records import measure_observation

TONIGHT_DAY = 5
"""The day, counted from the first test night, that is tonight."""


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Set the time the nights are judged at.

    Returns
    -------
    now : `list` [`float`]
        The time as its one item. A test may change it.
    """
    now = [FIRST_NIGHT + TONIGHT_DAY * 86400.0 + 3600.0]
    monkeypatch.setattr(performance_records.time, "time", lambda: now[0])
    return now


def _record_solve(observatory: Observatory, day: int, minute: float, **values: Any) -> None:
    """Store a plate solve of a night, 100 arcseconds off unless told."""
    observatory._context.records.record_alignment_attempt({
        "status": "aligned",
        "timestamp": FIRST_NIGHT + day * 86400.0 + 60.0 * minute,
        "target_name": "M 81",
        "ra": 148.9,
        "dec": 69.1,
        "delta_ra_arcsec": 60.0,
        "delta_dec_arcsec": 80.0,
        "pointing_error_arcsec": 100.0,
        "force_record": True,
        **values,
    })


def _frames(day: int, minutes: list[float], **values: Any) -> list[FrameRecord]:
    """Make frames of 30 seconds that began at some minutes of a night.

    Returns
    -------
    frames : `list` [`FrameRecord`]
        The frames.
    """
    start = FIRST_NIGHT + day * 86400.0
    return [
        make_frame(
            path=f"/frames/{day}_{minute}.fits",
            started_at=datetime.fromtimestamp(start + 60.0 * minute, UTC),
            exposure_s=30.0,
            **values,
        )
        for minute in minutes
    ]


def test_a_night_joins_guiding_solves_and_captures(observatory: Observatory, library: Library) -> None:
    """Each value comes from the analysis that measures it."""
    night = record_guiding_night(observatory, 0, lost=100)
    add_frames(library, 0, count=30)
    record_ekos_captures(observatory, 0, 30)
    _record_solve(observatory, 0, 1.0)
    _record_solve(
        observatory, 0, 2.0, pointing_error_arcsec=20.0, delta_ra_arcsec=12.0, delta_dec_arcsec=16.0
    )
    observatory._context.records.record_polar_alignment({
        "session_id": night,
        "timestamp": FIRST_NIGHT,
        "status": "aligned",
        "total_error_arcsec": 90.0,
        "source": POLAR_FROM_EKOS_ASSISTANT,
    })

    result = observatory.performance.get(night)
    analysis = night_analysis.guiding_night_analysis(observatory._context, night)

    assert result is not None
    assert result.night == night
    assert result.guiding_rms_arcsec == analysis.performance.rms_per_axis_arcsec
    assert result.guiding_lost_fraction == pytest.approx(0.2)
    assert result.pointing_error_arcsec == pytest.approx(60.0)
    assert result.polar_alignment_error_arcmin == pytest.approx(1.5)
    # 30 frames of 30 s, one a minute: 29 pauses of 30 s.
    assert result.time_lost_s == pytest.approx(29 * 30.0)
    assert result.target_ids == ["Target"]
    (run,) = result.guiding_runs
    assert run.guiding_rms_arcsec == analysis.performance.runs[0].rms_per_axis_arcsec
    assert (run.dec_rate_arcsec_per_s, run.written_by_ekos) == (7.5, True)
    assert run.started_at == datetime.fromtimestamp(FIRST_NIGHT + 60.0, UTC)
    (alignment,) = result.alignments
    assert alignment.initial_error_arcsec == pytest.approx(100.0)
    assert len(alignment.attempts) == 2
    assert set(result.notes) >= {item.plain_message or item.message for item in analysis.recommendations}


def test_a_night_with_nothing_recorded_is_none(observatory: Observatory, library: Library) -> None:
    """An unknown night is `None`, and text that is not a date is refused."""
    assert observatory.performance.get("2030-01-01") is None
    assert observatory.performance.get(date(2030, 1, 1)) is None
    with pytest.raises(InvalidArgumentError, match="night"):
        observatory.performance.get("yesterday")


def test_a_night_without_guiding_or_frames_measures_nothing(
    observatory: Observatory, library: Library
) -> None:
    """What was not measured is `None`, never zero."""
    record_ekos_captures(observatory, 0, 0)

    (result,) = observatory.performance.query()

    measured = result.model_dump(
        exclude={"night", "notes", "target_ids", "guiding_runs", "alignments", "configuration_id"}
    )
    assert set(measured.values()) == {None}
    assert "not measured" in str(result)


def test_nights_come_newest_first_and_are_paged(observatory: Observatory, library: Library) -> None:
    """A page works out only its own nights; `since` and `until` cut them."""
    nights = [record_guiding_night(observatory, day) for day in range(3)]
    add_frames(library, 3, count=3)
    _record_solve(observatory, 4, 1.0)
    everything = [
        observing_night_id(FIRST_NIGHT + 4 * 86400.0),
        observing_night_id(FIRST_NIGHT + 3 * 86400.0),
        *reversed(nights),
    ]

    page = observatory.performance.query(limit=2, offset=1)

    assert [item.night for item in observatory.performance.query()] == everything
    assert ([item.night for item in page], page.total, page.next_offset) == (everything[1:3], 5, 3)
    some = observatory.performance.query(
        since=datetime.fromtimestamp(FIRST_NIGHT + 86400.0, UTC),
        until=datetime.fromtimestamp(FIRST_NIGHT + 2 * 86400.0, UTC),
    )
    assert [item.night for item in some] == [nights[2], nights[1]]


def test_a_solve_that_failed_is_still_shown(observatory: Observatory, library: Library) -> None:
    """A failed solve has no position. It stays with its target, or alone."""
    failed = {
        "status": "failed",
        "ra": None,
        "dec": None,
        "delta_ra_arcsec": None,
        "delta_dec_arcsec": None,
        "pointing_error_arcsec": None,
    }
    _record_solve(observatory, 0, 1.0, **failed)
    _record_solve(observatory, 0, 2.0)
    _record_solve(observatory, 1, 1.0, **{**failed, "target_name": None})

    alone, joined = observatory.performance.query()

    assert [item.status for item in joined.alignments[0].attempts] == ["failed", "aligned"]
    assert [item.status for item in alone.alignments[0].attempts] == ["failed"]
    assert alone.alignments[0].mean_ra_deg is None
    assert alone.pointing_error_arcsec is None


def test_a_finished_night_is_worked_out_again_only_when_its_data_change(
    observatory: Observatory, library: Library, monkeypatch: pytest.MonkeyPatch, clock: list[float]
) -> None:
    """Tonight's frames and guide samples leave the earlier nights alone."""
    built: list[str] = []
    real = night_analysis.guiding_night_analysis

    def counted(context: Any, night: str, **values: Any) -> Any:
        """Remember the night, then analyze it.

        Returns
        -------
        analysis : `GuidingSessionAnalysis`
            The analysis.
        """
        built.append(night)
        return real(context, night, **values)

    monkeypatch.setattr(night_analysis, "guiding_night_analysis", counted)
    old = [record_guiding_night(observatory, day) for day in range(2)]
    add_frames(library, TONIGHT_DAY, count=3)
    tonight = observing_night_id(FIRST_NIGHT + TONIGHT_DAY * 86400.0)
    records = observatory._context.records

    def built_by(change: Any) -> list[str]:
        """Make a change, read every night, and list those worked out again.

        Returns
        -------
        nights : `list` [`str`]
            The nights, oldest first.
        """
        built.clear()
        change()
        observatory.performance.query()
        return sorted(built)

    def new_sample() -> None:
        """Store a guide sample of tonight."""
        records.record_guiding_samples([
            {"timestamp": clock[0], "dra": 0.1, "ddec": 0.1, "source": "phd2_live", "session_id": tonight}
        ])

    assert built_by(lambda: None) == [*old, tonight]
    assert built_by(lambda: None) == []
    assert built_by(new_sample) == [tonight]
    assert built_by(lambda: record_guiding_night(observatory, 1, sigma=2.0)) == [*old, tonight]


def test_limits_stored_with_a_tracking_risk_map_still_load() -> None:
    """A record written while the limits held a risk map loads without it."""
    old_map = {"ha_deg": [-180.0, 180.0], "dec_deg": [-90.0, 90.0], "scores": [[0.1, 0.2], [0.3, 0.4]]}

    limits = EquipmentLimits.model_validate({"trailing_arcsec": 1.5, "tracking_risk": old_map})
    envelope = PerformanceEnvelope.model_validate({
        "equipmentFingerprint": "telescope=a",
        "blurToleranceFraction": 0.1,
        "trackingRisk": old_map,
    })

    assert limits.trailing_arcsec == pytest.approx(1.5)
    assert "tracking_risk" not in limits.model_dump()
    assert envelope.equipment_fingerprint == "telescope=a"
    assert "tracking_risk" not in envelope.model_dump()


def test_the_limits_are_those_of_the_envelope(observatory: Observatory, library: Library) -> None:
    """Each limit has the envelope's value, and a note says what it means."""
    record_good_history(observatory, library)

    limits = observatory.performance.get_limits()
    envelope = get_performance_envelope(observatory._context)

    assert limits is not None
    # One camera pixel for both axes together, so this much for each.
    assert limits.guiding_rms_arcsec == pytest.approx(envelope.value("imaging_plate_scale") / 2**0.5)
    assert limits.trailing_arcsec == envelope.value("trailing_limit")
    assert limits.guide_excursion_arcsec == envelope.value("guide_excursion_limit")
    assert limits.guiding_lost_fraction == envelope.value("guide_lost_fraction_high_limit")
    # No night shows one yet, so it is worked out from the equipment.
    assert set(limits.refocus_interval_c) == {"None"}
    assert [note.split(":")[0] for note in limits.notes[:5]] == [
        "Guiding error",
        "Trailing",
        "Guiding jumps",
        "Lost guide frames",
        "Refocus, None",
    ]


def test_the_simulator_gets_the_star_width_behind_the_limits(
    observatory: Observatory, library: Library
) -> None:
    """It is the width that the guiding limit is worked out with."""
    from wayfindinglib.api.observatory.internal_calls import InternalCalls

    calls = InternalCalls(observatory._context)
    assert calls.measure_star_width() is None

    record_good_history(observatory, library)
    envelope = get_performance_envelope(observatory._context)

    assert calls.measure_star_width() == envelope.limit_inputs["guiding_rms_limit"]["fwhm_arcsec"]


def test_an_observation_is_measured_during_its_own_exposures(
    observatory: Observatory, library: Library
) -> None:
    """Guiding between the exposures, and before them, does not count."""
    night = record_guiding_night(observatory, 0, lost=100)
    samples = observatory._context.records.get_guiding_samples(session_id=night, limit=1000)
    frames = _frames(0, [2.0, 3.0, 4.0, 5.0])
    windows = [(FIRST_NIGHT + 60.0 * minute, FIRST_NIGHT + 60.0 * minute + 30.0) for minute in (2, 3, 4, 5)]
    own = [item for item in samples if any(first <= item["timestamp"] < last for first, last in windows)]
    from wayfindinglib.shared.performance_envelope import robust_median_and_spread

    result = measure_observation(observatory._context, night, "M 81", frames, [])

    spreads = [robust_median_and_spread([item[axis] for item in own])[1] for axis in ("dra", "ddec")]
    assert result is not None
    assert result.guiding_rms_arcsec == pytest.approx(math.hypot(*spreads) / math.sqrt(2.0))
    assert result.guiding_lost_fraction == pytest.approx(0.2)
    assert result.tracking_drift_arcsec_per_min is not None
    assert result.time_lost_s == pytest.approx(90.0)


def test_time_spent_on_another_observation_is_not_lost(observatory: Observatory, library: Library) -> None:
    """The pause in which another target was photographed does not count."""
    frames = _frames(0, [0.0, 1.0, 10.0])
    other = _frames(0, [3.0, 4.0])
    night = observing_night_id(FIRST_NIGHT)

    result = measure_observation(observatory._context, night, "M 81", frames, other)

    assert result is not None
    assert result.time_lost_s == pytest.approx(30.0)
    assert result.guiding_rms_arcsec is None
    assert result.guiding_lost_fraction is None
    assert any("guide logs" in note for note in result.notes)


def test_the_pointing_error_is_that_of_the_first_solve_after_the_slew(
    observatory: Observatory, library: Library
) -> None:
    """A solve on another target, or before its exposures, is not used."""
    _record_solve(observatory, 0, 1.0, target_name="M 57", pointing_error_arcsec=999.0)
    _record_solve(observatory, 0, 5.0, target_name=None, pointing_error_arcsec=70.0)
    _record_solve(observatory, 0, 6.0, target_name="m_81", pointing_error_arcsec=5.0)
    night = observing_night_id(FIRST_NIGHT)
    first, second = _frames(0, [2.0, 3.0]), _frames(0, [7.0, 8.0])

    later = measure_observation(observatory._context, night, "M 81", second, first)
    earlier = measure_observation(observatory._context, night, "M 57", first, second)

    assert later is not None
    assert earlier is not None
    assert later.pointing_error_arcsec == pytest.approx(70.0)
    assert earlier.pointing_error_arcsec == pytest.approx(999.0)


def test_the_focus_change_counts_from_the_last_autofocus(observatory: Observatory, library: Library) -> None:
    """The first frame after an autofocus run gives the temperature then."""
    night = observing_night_id(FIRST_NIGHT)
    observatory._context.butler.put(
        EkosSessionContext(
            id="focus",
            session_id=night,
            started_at=FIRST_NIGHT,
            ended_at=FIRST_NIGHT + 7200.0,
            autofocus_runs=[
                EkosAutofocusRun(timestamp=FIRST_NIGHT + 60.0, succeeded=True),
                EkosAutofocusRun(timestamp=FIRST_NIGHT + 600.0, succeeded=False),
            ],
        ),
        "ekos_session_context",
        {"id": "focus"},
    )
    before = _frames(0, [0.0], focuser_temperature_c=30.0)
    other = _frames(0, [2.0], focuser_temperature_c=12.0)
    own = _frames(0, [20.0], focuser_temperature_c=10.0) + _frames(0, [21.0], focuser_temperature_c=9.5)

    result = measure_observation(observatory._context, night, "M 81", [*before, *own], other)
    unfocused = measure_observation(observatory._context, night, "M 81", before, other)

    assert result is not None
    assert unfocused is not None
    assert result.focus_change_c == pytest.approx(2.5)
    assert unfocused.focus_change_c is None


def test_an_observation_with_no_dated_frame_has_no_performance(
    observatory: Observatory, library: Library
) -> None:
    """Without a time nothing can be cut out of the logs."""
    night = observing_night_id(FIRST_NIGHT)
    assert measure_observation(observatory._context, night, "M 81", [make_frame()], []) is None


def test_a_printed_performance_starts_with_the_guiding_error() -> None:
    """The headline comes first, and an unknown value says so."""
    text = str(
        ObservationPerformance(guiding_rms_arcsec=0.82, guiding_lost_fraction=0.01, notes=["Windy night."])
    )
    assert text.splitlines()[0] == "Guiding error          0.82 arcsec per axis   (look at this first)"
    assert "1.0% of the guide frames" in text
    assert "Pointing error       not measured" in text
    assert text.splitlines()[-1] == "  Windy night."
    assert str(NightPerformance(night="2026-09-24")).splitlines()[0] == "Night of 2026-09-24"


def test_each_filter_has_its_own_refocus_limit(observatory: Observatory, library: Library) -> None:
    """Spectra take the value set for them; pictures, one pixel of blur."""
    observatory._context.config.update_config({"Observatory.Filters": {"available": "L, SPEC"}})

    limits = observatory.performance.get_limits()

    assert set(limits.refocus_interval_c) == {"Luminance", "Star Analyzer 200"}
    assert limits.refocus_interval_c["Star Analyzer 200"] == pytest.approx(2.8)
    assert sum(note.startswith("Refocus, ") for note in limits.notes) == 2


@pytest.mark.parametrize(("nights", "expected"), [(2, "optics"), (3, "measured")])
def test_a_measured_refocus_amount_needs_three_nights(
    observatory: Observatory,
    library: Library,
    monkeypatch: pytest.MonkeyPatch,
    nights: int,
    expected: str,
) -> None:
    """One or two nights are too few to go by; the note says how many."""
    observatory._context.config.update_config({"Observatory.Filters": {"available": "L"}})
    names = [f"2026-10-{day:02d}" for day in range(1, nights + 1)]
    monkeypatch.setattr(
        performance_records, "_read_nights", lambda _context: SimpleNamespace(names=lambda: names)
    )
    monkeypatch.setattr(performance_records, "_equipment_refocus_degc", lambda _context: 1.6)
    monkeypatch.setattr(
        performance_records,
        "_focus_drift",
        lambda *_: (SimpleNamespace(refocus_interval_degc=0.7), []),
    )

    limits, notes = performance_records._refocus_limits(observatory._context)

    assert limits == {"Luminance": pytest.approx(0.7 if expected == "measured" else 1.6)}
    assert ("2 nights so far" in notes[0]) == (expected == "optics")


def test_a_night_written_with_a_pointing_model_is_still_read() -> None:
    """A night a script saved from an older version loads without it."""
    saved = (
        '{"night": "2026-09-24", "pointing_error_arcsec": 60.0, "alignments": [], '
        '"pointing_model": {"sample_count": 12, "raw_rms_arcsec": 41.2, "residual_rms_arcsec": 2.1, '
        '"me_arcsec": 60.0, "confidence": "high"}, "health": null}'
    )

    night = NightPerformance.model_validate_json(saved)

    assert (night.night, night.pointing_error_arcsec) == ("2026-09-24", 60.0)
    assert "pointing_model" not in night.model_dump()
