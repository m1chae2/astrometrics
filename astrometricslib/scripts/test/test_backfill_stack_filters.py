"""Tests for the stack filter backfill.

The script fills each configuration's filters from the frames of the targets,
the filter of each saved stack entry, and the entry of each saved spectral
stack that has none. A fake library stands in for the real one.
"""

from types import SimpleNamespace

import pytest

from astrometricslib.models.observatory_configuration import (
    Camera,
    Filter,
    ObservatoryConfiguration,
    Telescope,
)
from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target
from astrometricslib.scripts import backfill_stack_filters as backfill

CAMERA = "Mono"


def _configuration(filters: tuple[Filter, ...] = ()) -> ObservatoryConfiguration:
    """Make the one configuration of the test camera behind a 400 mm optic.

    Returns
    -------
    configuration : `ObservatoryConfiguration`
        The configuration, with the given filters.
    """
    return ObservatoryConfiguration(
        id="c1",
        name="Mono on scope",
        telescope=Telescope(id="scope", name="Scope", focal_length_mm=400.0),
        camera=Camera(
            id="camera", name=CAMERA, pixel_size_um=3.76, sensor_width_px=3008, sensor_height_px=3008
        ),
        filters=filters,
    )


def _frame(path: str, filter_name: str) -> FrameRecord:
    """Make a light frame of the test setup.

    Returns
    -------
    frame : `FrameRecord`
        The frame, pointing at configuration ``c1``.
    """
    return FrameRecord(
        path=path,
        camera=CAMERA,
        focalLengthMm=400.0,
        filter=filter_name,
        role="LIGHT",
        configurationId="c1",
    )


def _target() -> Target:
    """Make a target with luminance and grating frames and two old stacks.

    The imaging entry has no filter. The spectral stack has a file but no
    entry.

    Returns
    -------
    target : `Target`
        The target.
    """
    target = Target(id="Vega")
    target.frames = [
        _frame("/l1.fits", "Luminance"),
        _frame("/l2.fits", "Luminance"),
        _frame("/s1.fits", "Star Analyzer 200"),
    ]
    target.stacks = [
        StackConfigurationResult(
            configuration_key="Mono@400mm", configuration_id="c1", stacked_image="/Vega_L_Stacked.fits"
        )
    ]
    target.spectral_stacking.stacked_image = "/Vega_SPEC_Stacked.fits"
    return target


def test_a_configuration_gets_the_filters_its_frames_carry() -> None:
    """Luminance is an image filter, the Star Analyzer a grating."""
    configuration = _configuration()
    found = backfill.collect_filters([_target()], [configuration])

    (change,) = backfill.decide_configurations([configuration], found)

    assert [(new.name, new.grating) for new in change.added] == [
        ("Luminance", False),
        ("Star Analyzer 200", True),
    ]
    listed = _configuration((Filter(name="Luminance"),))
    (change,) = backfill.decide_configurations([listed], found)
    assert [new.name for new in change.added] == ["Star Analyzer 200"]
    complete = _configuration((Filter(name="Luminance"), Filter(name="Star Analyzer 200", grating=True)))
    assert backfill.decide_configurations([complete], found) == []


def test_a_stack_gets_the_filter_named_in_its_file_and_a_spectral_entry_is_made() -> None:
    """The imaging entry takes Luminance; the spectral stack gets an entry."""
    target = _target()
    plan = backfill.decide_target(target, [_configuration()])

    assert [(stack.configuration_key, name) for stack, name, _ in plan.stack_filters] == [
        ("Mono@400mm", "Luminance")
    ]
    ((entry, _),) = plan.new_entries
    assert (entry.configuration_key, entry.configuration_id, entry.filter) == (
        "Mono@400mm",
        "c1",
        "Star Analyzer 200",
    )
    assert entry.stacked_image == "/Vega_SPEC_Stacked.fits" and entry.frames_stacked == 1
    assert plan.unresolved == []
    assert backfill.apply_plan(target, plan) == 2
    assert [stack.filter for stack in target.stacks] == ["Luminance", "Star Analyzer 200"]
    assert backfill.decide_target(target, [_configuration()]).changed is False


def test_a_stack_with_several_filters_and_no_tag_is_left_alone_and_reported() -> None:
    """Nothing settles the filter of a mixed stack, so it is listed."""
    target = _target()
    target.stacks[0].stacked_image = "/Vega_Stacked.fits"
    target.frames.append(_frame("/r1.fits", "Red"))

    plan = backfill.decide_target(target, [_configuration()])

    assert plan.stack_filters == []
    assert len(plan.unresolved) == 1 and "Luminance, R" in plan.unresolved[0]


def test_a_dry_run_saves_nothing_and_a_run_saves_the_configuration_and_the_target(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The dry run changes nothing; a run updates and saves them once."""
    target = _target()
    saved: list[Target] = []
    updated: list[tuple[ObservatoryConfiguration, tuple[Filter, ...]]] = []
    configuration = _configuration()
    library = SimpleNamespace(
        targets=SimpleNamespace(
            query=lambda include_empty: SimpleNamespace(items=[target]), update=saved.append
        ),
        observatories=SimpleNamespace(
            configurations=SimpleNamespace(
                update=lambda stored, filters: updated.append((stored, tuple(filters)))
            )
        ),
    )
    monkeypatch.setattr(backfill, "Astrometrics", lambda: library)
    monkeypatch.setattr(backfill, "get_configuration", lambda: None)
    monkeypatch.setattr(
        backfill, "ObservatoryConfigurationStore", lambda config: SimpleNamespace(all=lambda: [configuration])
    )

    assert backfill.main(["--dry-run"]) == 0
    assert saved == [] and updated == [] and target.stacks[0].filter == ""
    output = capsys.readouterr().out
    assert "would add filters to configuration 'Mono on scope'" in output
    assert "would add spectral stack entry" in output

    assert backfill.main([]) == 0
    assert saved == [target]
    assert [new.name for new in updated[0][1]] == ["Luminance", "Star Analyzer 200"]
    assert [stack.filter for stack in target.stacks] == ["Luminance", "Star Analyzer 200"]
    assert backfill.main([]) == 0
    assert saved == [target]
