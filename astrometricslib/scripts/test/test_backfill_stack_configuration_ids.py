"""Tests for the stack configuration id backfill.

The script fills ``configuration_id`` on saved stack entries from the
stack's frames, or from the stored configuration with the stack's camera and
focal length, and saves each changed target. A fake library stands in for the
real one.
"""

from types import SimpleNamespace

import pytest

from astrometricslib.models.observatory_configuration import Camera, ObservatoryConfiguration, Telescope
from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target
from astrometricslib.scripts import backfill_stack_configuration_ids as backfill


def _configuration(configuration_id: str, camera: str, focal_length_mm: float) -> ObservatoryConfiguration:
    """Make a configuration of one camera behind one telescope.

    Returns
    -------
    configuration : `ObservatoryConfiguration`
        The configuration.
    """
    return ObservatoryConfiguration(
        id=configuration_id,
        telescope=Telescope(id="scope", name="Scope", focal_length_mm=focal_length_mm),
        camera=Camera(
            id="camera", name=camera, pixel_size_um=3.76, sensor_width_px=3008, sensor_height_px=3008
        ),
    )


def _target(frame_configuration_id: str | None = None) -> Target:
    """Make a target with one mono stack and one frame of it.

    Returns
    -------
    target : `Target`
        The target; its stack has no configuration id.
    """
    target = Target(id="M 31")
    target.frames = [
        FrameRecord(
            path="/f.fits",
            camera="Mono",
            focalLengthMm=400.0,
            filter="Luminance",
            configurationId=frame_configuration_id,
        )
    ]
    target.stacking.stacks = [
        StackConfigurationResult(
            configuration_key="Mono@400mm", camera="Mono", focal_length_mm=400.0, stacked_image="/s.fits"
        )
    ]
    return target


def test_the_frames_configuration_is_used_when_they_agree() -> None:
    """Frames that all point at one configuration give the stack's id."""
    (decision,) = backfill.decide_target(_target("c9"), [_configuration("c1", "Mono", 400.0)])

    assert decision.configuration_id == "c9"
    assert "frames" in decision.reason


def test_the_camera_and_focal_length_are_matched_otherwise() -> None:
    """Frames with no id fall back to the one configuration that fits."""
    configurations = [_configuration("c1", "Mono", 400.0), _configuration("c2", "Color", 300.0)]

    (decision,) = backfill.decide_target(_target(), configurations)

    assert decision.configuration_id == "c1"


def test_a_stack_no_configuration_fits_is_reported_and_left_alone() -> None:
    """No match, or several, gives no id and a reason."""
    target = _target()
    (none_fit,) = backfill.decide_target(target, [_configuration("c2", "Color", 300.0)])
    (several,) = backfill.decide_target(
        target, [_configuration("c1", "Mono", 400.0), _configuration("c3", "Mono", 400.0)]
    )

    assert none_fit.configuration_id is None and "no stored configuration" in none_fit.reason
    assert several.configuration_id is None and "several" in several.reason
    assert backfill.apply_decisions(target, [none_fit, several]) == 0
    assert target.stacking.stacks[0].configuration_id is None


def test_a_stack_that_has_an_id_is_never_changed() -> None:
    """Only entries without an id get a decision."""
    target = _target()
    target.stacking.stacks[0].configuration_id = "kept"

    assert backfill.decide_target(target, [_configuration("c1", "Mono", 400.0)]) == []


def test_a_dry_run_saves_nothing_and_a_run_saves_each_changed_target(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The dry run saves nothing; a real run sets the id and saves it."""
    target = _target()
    saved: list[Target] = []
    library = SimpleNamespace(
        targets=SimpleNamespace(
            query=lambda include_empty: SimpleNamespace(items=[target]),
            update=saved.append,
        )
    )
    monkeypatch.setattr(backfill, "Astrometrics", lambda: library)
    monkeypatch.setattr(backfill, "get_configuration", lambda: None)
    monkeypatch.setattr(
        backfill,
        "ObservatoryConfigurationStore",
        lambda config: SimpleNamespace(all=lambda: [_configuration("c1", "Mono", 400.0)]),
    )

    assert backfill.main(["--dry-run"]) == 0
    assert saved == [] and target.stacking.stacks[0].configuration_id is None
    assert "would set c1" in capsys.readouterr().out

    assert backfill.main([]) == 0
    assert saved == [target] and target.stacking.stacks[0].configuration_id == "c1"
    assert backfill.main([]) == 0
    assert saved == [target]
