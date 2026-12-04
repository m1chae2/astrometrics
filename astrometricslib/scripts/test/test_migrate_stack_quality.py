"""Tests for the stack quality migration.

The script copies a target's old per-stack summaries onto its stack entries
and fills ``stacks_used`` on photometry and spectral variation, saving each
changed target. A fake library stands in for the real one.
"""

from types import SimpleNamespace

import pytest

from astrometricslib.models.quality.quality_summary import (
    AstrometryQualitySummary,
    PhotometryQualitySummary,
    SpectroscopyQualitySummary,
    StackQualitySummary,
)
from astrometricslib.models.target import StackConfigurationResult, Target
from astrometricslib.pipelines.shared.provenance_recording import stacked_image_entity_id
from astrometricslib.scripts import migrate_stack_quality as migrate


def _stack(path: str, configuration_id: str) -> StackConfigurationResult:
    """Make a stack entry with no summaries.

    Returns
    -------
    stack : `StackConfigurationResult`
        The entry.
    """
    return StackConfigurationResult(
        configuration_key=configuration_id, configuration_id=configuration_id, stacked_image=path
    )


def _summary(cls: type, tag: str, entity_id: str | None = None) -> object:
    """Make a bare summary that carries a tag in its target id.

    Returns
    -------
    summary : `object`
        The summary, built without its metrics.
    """
    return cls.model_construct(target_id=tag, upstream_entity_id=entity_id, stacks_used=[])


def _target() -> Target:
    """Make a target with two imaging stacks and one spectral stack.

    Returns
    -------
    target : `Target`
        The target; its main imaging stack is ``/a.fits`` and its main
        spectral stack is ``/s.fits``.
    """
    target = Target(id="M 31")
    target.stacks = [_stack("/a.fits", "c1"), _stack("/b.fits", "c2"), _stack("/s.fits", "c3")]
    target.stacking.stacked_image = "/a.fits"
    target.spectral_stacking.stacked_image = "/s.fits"
    return target


def test_stacking_and_spectral_stacking_go_to_their_main_stacks() -> None:
    """The two stacking summaries land on the entries for the main images."""
    target = _target()
    target.stacking.quality_summary = _summary(StackQualitySummary, "img")
    target.spectral_stacking.quality_summary = _summary(StackQualitySummary, "spec")

    migrate.apply_decisions(target, migrate.decide_target(target))

    assert target.stacks[0].quality.stacking.target_id == "img"
    assert target.stacks[2].quality.stacking.target_id == "spec"
    assert target.stacks[1].quality.stacking is None
    assert target.stacking.quality_summary is not None


def test_astrometry_and_spectroscopy_follow_their_provenance_id() -> None:
    """A summary goes to the stack its upstream entity id names."""
    target = _target()
    target.quality.astrometry = _summary(
        AstrometryQualitySummary, "ast", stacked_image_entity_id("M 31", "/b.fits")
    )
    target.quality.spectroscopy = _summary(SpectroscopyQualitySummary, "sp", None)

    decisions = migrate.decide_target(target)
    migrate.apply_decisions(target, decisions)

    assert target.stacks[1].quality.astrometry.target_id == "ast"
    assert target.stacks[0].quality.astrometry is None
    assert target.stacks[2].quality.spectroscopy.target_id == "sp"
    assert "provenance id names" in decisions[0].reason


def test_an_unknown_id_falls_back_to_the_main_stack() -> None:
    """With no stack carrying the id, the main imaging stack is used."""
    target = _target()
    target.quality.astrometry = _summary(AstrometryQualitySummary, "ast", "entity:gone")

    (decision,) = migrate.decide_target(target)
    migrate.apply_decisions(target, [decision])

    assert decision.outcome == "move" and "used the main imaging stack" in decision.reason
    assert target.stacks[0].quality.astrometry.target_id == "ast"


def test_a_summary_with_no_matching_stack_is_left_in_place() -> None:
    """No id match and no main stack entry: nothing moves."""
    target = _target()
    target.stacking.stacked_image = "/missing.fits"
    target.quality.astrometry = _summary(AstrometryQualitySummary, "ast", None)

    (decision,) = migrate.decide_target(target)

    assert decision.outcome == "unmatched"
    assert migrate.apply_decisions(target, [decision]) == 0
    assert target.quality.astrometry is not None
    assert all(stack.quality.astrometry is None for stack in target.stacks)


def test_a_stack_summary_already_set_is_not_overwritten() -> None:
    """A different summary on the stack stays and is reported as kept."""
    target = _target()
    target.stacks[0].quality.stacking = _summary(StackQualitySummary, "newer")
    target.stacking.quality_summary = _summary(StackQualitySummary, "older")

    (decision,) = migrate.decide_target(target)
    migrate.apply_decisions(target, [decision])

    assert decision.outcome == "kept"
    assert target.stacks[0].quality.stacking.target_id == "newer"


def test_stacks_used_is_filled_for_photometry_and_variation() -> None:
    """Empty ``stacks_used`` gets the main stack; a filled one is left."""
    target = _target()
    target.quality.photometry = _summary(PhotometryQualitySummary, "ph")
    target.quality.spectroscopy_variation = _summary(SpectroscopyQualitySummary, "var")

    migrate.apply_decisions(target, migrate.decide_target(target))

    assert [(used.configuration_id, used.path) for used in target.quality.photometry.stacks_used] == [
        ("c1", "/a.fits")
    ]
    assert [
        (used.configuration_id, used.path) for used in target.quality.spectroscopy_variation.stacks_used
    ] == [("c3", "/s.fits")]
    assert migrate.decide_target(target) == []


def test_a_dry_run_saves_nothing_and_a_second_run_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The dry run writes nothing; a run saves once; a rerun saves nothing."""
    target = _target()
    target.stacking.quality_summary = _summary(StackQualitySummary, "img")
    saved: list[Target] = []
    library = SimpleNamespace(
        targets=SimpleNamespace(
            query=lambda include_empty: SimpleNamespace(items=[target]), update=saved.append
        )
    )
    monkeypatch.setattr(migrate, "Astrometrics", lambda: library)

    assert migrate.main(["--dry-run"]) == 0
    assert saved == [] and target.stacks[0].quality.stacking is None
    assert "would move 1" in capsys.readouterr().out

    assert migrate.main([]) == 0
    assert saved == [target] and target.stacks[0].quality.stacking.target_id == "img"
    assert migrate.main([]) == 0
    assert saved == [target]
