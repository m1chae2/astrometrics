"""Purpose: Tests for `judge_star_result`, the trust check of one star.

Description: Checks that the task reads the star through the science library's
``stars`` catalog, refuses an unknown star or one that belongs to other
targets, returns the statements in priority order, and cites each per-star
result by star, run and statistic.
"""

from types import SimpleNamespace

import pytest

from astrometricslib import Target
from astrometricslib.exceptions import NotFoundError
from wayfindinglib.models.quality.statements import StatementKind
from wayfindinglib.tasks.planning_tasks.result_judgment_tasks import judge_star_result


def _star(
    star_id: str = "s1",
    target_ids: list[str] | None = None,
    spectra: list | None = None,
    variability: list | None = None,
) -> SimpleNamespace:
    """Build a stand-in star record.

    Parameters
    ----------
    star_id : `str`, optional
        The star's id.
    target_ids : `list` [`str`], optional
        The targets the star is recorded for.
    spectra : `list`, optional
        Stand-in spectra; the first is the star's best spectrum.
    variability : `list`, optional
        Stand-in variability results.

    Returns
    -------
    star : `types.SimpleNamespace`
        Has the fields `judge_star_result` reads.
    """
    spectra = spectra or []
    return SimpleNamespace(
        id=star_id,
        target_ids=target_ids or [],
        spectrum=spectra[0] if spectra else None,
        variability=variability or [],
        _photometry_summary=lambda: None,
    )


def _library(*stars: SimpleNamespace) -> SimpleNamespace:
    """Build a stand-in science library holding some stars.

    Returns
    -------
    library : `SimpleNamespace`
        Has a ``stars`` catalog with ``get``.
    """
    by_id = {star.id: star for star in stars}
    return SimpleNamespace(stars=SimpleNamespace(get=lambda object_id, **_: by_id.get(object_id)))


TARGET = Target(id="T", name="T")
"""The target the test stars belong to."""


def _poor_spectrum_star() -> SimpleNamespace:
    """Build a star with an uncertain subtype and a period search.

    Returns
    -------
    star : `types.SimpleNamespace`
        The star, recorded for target ``T``.
    """
    spectrum = SimpleNamespace(
        job_id="job-1",
        classification=SimpleNamespace(
            spectral_type="K2",
            spectral_type_range=("K0", "K5"),
            class_probability=0.7,
            reason=None,
        ),
    )
    variability = SimpleNamespace(
        point_count=20,
        periodogram=SimpleNamespace(
            best_period_days=1.5,
            verdict="possible",
            false_alarm_probability=0.03,
            family_wise_false_alarm_probability=None,
            cycles_observed=None,
            unconfirmed=False,
            verdict_checks=[],
            notes=[],
        ),
        transit_candidate=None,
    )
    return _star("s1", ["T"], [spectrum], [variability])


def test_statements_come_back_in_priority_order() -> None:
    """Warnings come before recommendations and missing-data notes."""
    statements = judge_star_result(
        _poor_spectrum_star(), astrometrics=_library(_poor_spectrum_star()), target=TARGET
    )

    kinds = [statement.kind for statement in statements]
    assert kinds[0] == StatementKind.WARNING
    assert kinds == sorted(kinds, key=lambda kind: list(StatementKind).index(kind))
    assert all(
        statement.evidence or statement.kind == StatementKind.INSUFFICIENT_DATA for statement in statements
    )
    assert any(statement.rule == "period_use_result" for statement in statements)


def test_a_star_with_no_results_says_what_is_missing() -> None:
    """A star with no spectrum and no search gets one missing-data note."""
    star = _star("s2", ["T"])

    (statement,) = judge_star_result(star, astrometrics=_library(star), target=TARGET)

    assert statement.kind == StatementKind.INSUFFICIENT_DATA
    assert "Missing" in statement.reason


def test_an_unknown_star_is_not_found() -> None:
    """A star that is not in the catalog raises `NotFoundError`."""
    with pytest.raises(NotFoundError):
        judge_star_result(_star("nope"), astrometrics=_library(), target=TARGET)


def test_a_star_of_other_targets_is_not_found() -> None:
    """A star recorded only for other targets is refused for this one."""
    with pytest.raises(NotFoundError) as caught:
        other = _star("s1", ["Other"])
        judge_star_result(other, astrometrics=_library(other), target=TARGET)

    assert caught.value.details["target_id"] == "T"


def test_a_star_with_no_recorded_targets_is_judged() -> None:
    """A star that lists no targets is not refused."""
    star = _star("s3")

    (statement,) = judge_star_result(star, astrometrics=_library(star))

    assert statement.rule == "no_star_result"
