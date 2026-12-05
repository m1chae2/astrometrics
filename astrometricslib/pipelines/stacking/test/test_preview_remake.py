"""Tests for making a stack's preview again without restacking.

The preview step itself is faked. These tests check that the stack file is
left alone, the old pictures are kept and put back on a failure, the
overrides reach the step, and that
`processing.enhancement.run` keeps a picture that is up to date unless forced.
"""

import json
import os
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib import EnhancementSettings, ProcessingPipelines, Target
from astrometricslib.exceptions import InvalidArgumentError, NotFoundError, ProcessingError
from astrometricslib.models.target import StackConfigurationResult
from astrometricslib.pipelines.shared.stack_preview_path import (
    preview_path_for,
    preview_settings_path_for,
    processed_fits_path_for,
)
from astrometricslib.pipelines.stacking.post_processing import preview_remake
from astrometricslib.pipelines.stacking.post_processing.preview_remake import (
    PREVIOUS_PICTURES_FOLDER,
    remake_stack_preview,
)
from astrometricslib.pipelines.stacking.post_processing.preview_settings import PreviewSettings


@pytest.fixture
def stacked(tmp_path: Path) -> Path:
    """Make a stack with a preview JPEG and a processed FITS beside it.

    Returns
    -------
    stack : `pathlib.Path`
        The stack file.
    """
    folder = tmp_path / "NGC 7331"
    folder.mkdir()
    path = folder / "NGC_7331_L_Stacked.fits"
    path.write_bytes(b"stack")
    Path(preview_path_for(str(path))).write_bytes(b"old jpeg")
    Path(processed_fits_path_for(str(path))).write_bytes(b"old fits")
    Path(preview_settings_path_for(str(path))).write_bytes(b"old record")
    return path


RECORD = {
    "made_at": "2026-10-31T01:02:03+00:00",
    "settings_used": {
        "denoise": True,
        "denoise_strength": 0.5,
        "star_toning": False,
        "starnet": False,
        "bright_object": False,
    },
    "steps_run": ["GraXpert done"],
    "custom": True,
}
"""A record as the preview step writes it."""


def make_target(stack: Path, spectral: bool = False) -> Target:
    """Make a target that shows the given stack.

    Returns
    -------
    target : `Target`
        With the stack set.
    """
    target = Target(id="NGC 7331")
    target.stacks.append(
        StackConfigurationResult(
            configuration_key="Cam@400mm",
            filter="Star Analyzer 200" if spectral else "Luminance",
            stacked_image=str(stack),
        )
    )
    return target


def fake_preview(
    monkeypatch: pytest.MonkeyPatch, succeeds: bool = True, write_record: bool = True
) -> list[PreviewSettings | None]:
    """Replace the preview step with one that writes new pictures.

    Returns
    -------
    seen : `list`
        The settings each call was given.
    """
    seen: list[PreviewSettings | None] = []

    def write(
        stacked_path: str,
        settings: PreviewSettings | None = None,
        steps_log: list | None = None,
        skipped_steps: list | None = None,
        background_outcomes: list | None = None,
        object_category: str | None = None,
        target_anchor: object | None = None,
    ) -> str | None:
        """Remove the old pictures and write new ones, as the real step does.

        Returns
        -------
        preview_path : `str` or `None`
            The new picture, or `None` if told to fail.
        """
        seen.append(settings)
        for old in (preview_path_for(stacked_path), processed_fits_path_for(stacked_path)):
            if os.path.exists(old):
                os.remove(old)
        if steps_log is not None:
            steps_log.extend(["GraXpert done", "Star toning done"])
        if not succeeds:
            return None
        Path(preview_path_for(stacked_path)).write_bytes(b"new jpeg")
        Path(processed_fits_path_for(stacked_path)).write_bytes(b"new fits")
        if write_record:
            Path(preview_settings_path_for(stacked_path)).write_text(json.dumps(RECORD))
        return preview_path_for(stacked_path)

    monkeypatch.setattr(preview_remake, "write_stack_preview", write)
    return seen


def test_a_remake_replaces_the_pictures_and_leaves_the_stack_alone(
    stacked: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """New pictures replace the old, which are kept; the stack is untouched."""
    seen = fake_preview(monkeypatch)
    target = make_target(stacked)
    settings = PreviewSettings(denoise=False)

    result = remake_stack_preview(target, False, settings)

    assert seen == [settings]
    assert Path(result.preview_path).read_bytes() == b"new jpeg"
    assert stacked.read_bytes() == b"stack"
    assert result.stack_file_unchanged is True
    assert result.steps_run == ["GraXpert done", "Star toning done"]
    kept = {Path(path).name: Path(path).read_bytes() for path in result.previous_pictures}
    assert kept == {
        "NGC_7331_L_Stacked_preview.jpg": b"old jpeg",
        "NGC_7331_L_Stacked_processed.fits": b"old fits",
        "NGC_7331_L_Stacked_preview_settings.json": b"old record",
    }
    assert (stacked.parent / PREVIOUS_PICTURES_FOLDER).is_dir()


def test_the_result_carries_what_made_the_picture(stacked: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The settings come from the record the preview step saved."""
    fake_preview(monkeypatch)

    result = remake_stack_preview(make_target(stacked), False, PreviewSettings())

    assert result.preview_settings is not None
    assert result.preview_settings.settings_used.denoise_strength == pytest.approx(0.5)
    assert result.preview_settings.custom is True


def test_a_missing_record_means_unknown(stacked: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With no record the settings are None, never a default."""
    fake_preview(monkeypatch, write_record=False)

    result = remake_stack_preview(make_target(stacked), False, PreviewSettings())

    assert result.preview_settings is None


def test_keep_previous_off_copies_nothing(stacked: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without keep_previous there is no previous-pictures folder."""
    fake_preview(monkeypatch)

    result = remake_stack_preview(make_target(stacked), False, PreviewSettings(), keep_previous=False)

    assert result.previous_pictures == []
    assert not (stacked.parent / PREVIOUS_PICTURES_FOLDER).exists()


def test_a_failed_remake_puts_the_old_pictures_back(stacked: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failure after the step removed the old pictures restores them."""
    fake_preview(monkeypatch, succeeds=False)

    with pytest.raises(ProcessingError, match="put back") as raised:
        remake_stack_preview(make_target(stacked), False, PreviewSettings())

    assert Path(preview_path_for(str(stacked))).read_bytes() == b"old jpeg"
    assert Path(processed_fits_path_for(str(stacked))).read_bytes() == b"old fits"
    assert raised.value.details["steps_run"] == ["GraXpert done", "Star toning done"]


def test_a_target_without_a_stack_is_an_error(tmp_path: Path) -> None:
    """No stack file means nothing to make a picture of."""
    with pytest.raises(NotFoundError, match="has no stack"):
        remake_stack_preview(Target(id="T"), False, PreviewSettings())
    target = Target(id="T")
    target.stacks.append(
        StackConfigurationResult(configuration_key="main", stacked_image=str(tmp_path / "gone.fits"))
    )
    with pytest.raises(NotFoundError, match="is missing"):
        remake_stack_preview(target, False, PreviewSettings())
    with pytest.raises(NotFoundError, match="has no spectral stack"):
        remake_stack_preview(Target(id="T"), True, PreviewSettings())


def add_configuration_stack(target: Target, folder: Path) -> Path:
    """Give a target a second stack, from another camera and optic.

    Parameters
    ----------
    target : `Target`
        The target, with one stack.
    folder : `pathlib.Path`
        Where the stack goes.

    Returns
    -------
    stack : `pathlib.Path`
        The other configuration's stack, with its own old pictures.
    """
    other = folder / "NGC_7331_Nikon_DSLR_DSC_D5300_300mm.fits"
    other.write_bytes(b"other stack")
    Path(preview_path_for(str(other))).write_bytes(b"other old jpeg")
    main = target.stacks[0].stacked_image
    target.stacks = [
        StackConfigurationResult(
            configuration_key="ASI533@405mm",
            camera="ZWO ASI533MM Pro",
            focal_length_mm=405.0,
            filter="Luminance",
            stacked_image=main,
        ),
        StackConfigurationResult(
            configuration_key="Nikon@300mm",
            camera="Nikon DSLR DSC D5300",
            focal_length_mm=300.0,
            filter="Luminance",
            stacked_image=str(other),
        ),
    ]
    return other


def test_a_remake_of_another_configuration_writes_only_its_own_pictures(
    stacked: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The named stack gets new pictures; the other stack's pictures stay."""
    fake_preview(monkeypatch)
    target = make_target(stacked)
    other = add_configuration_stack(target, stacked.parent)

    result = remake_stack_preview(target, False, PreviewSettings(), stack_path=str(other))

    assert result.stack_path == str(other)
    assert result.preview_path == preview_path_for(str(other))
    assert Path(result.preview_path).read_bytes() == b"new jpeg"
    assert other.read_bytes() == b"other stack"
    assert Path(preview_path_for(str(stacked))).read_bytes() == b"old jpeg"
    assert Path(processed_fits_path_for(str(stacked))).read_bytes() == b"old fits"
    assert [stack.stacked_image for stack in target.stacks] == [str(stacked), str(other)]


def test_a_stack_that_is_not_the_targets_is_refused(stacked: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only a stack the target records is remade."""
    seen = fake_preview(monkeypatch)
    target = make_target(stacked)
    other = add_configuration_stack(target, stacked.parent)

    with pytest.raises(InvalidArgumentError, match="is not a stack"):
        remake_stack_preview(target, False, PreviewSettings(), stack_path="/elsewhere/X.fits")
    with pytest.raises(InvalidArgumentError, match="is not a spectral stack"):
        remake_stack_preview(
            make_target(stacked, spectral=True), True, PreviewSettings(), stack_path=str(other)
        )
    assert seen == []


def test_the_method_passes_the_stack_and_saves_nothing(
    stacked: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``enhancement.run`` hands the stack on and saves nothing."""
    saved: list[int] = []
    pipelines = make_pipelines(saved, monkeypatch)
    fake_preview(monkeypatch)
    target = make_target(stacked)
    other = add_configuration_stack(target, stacked.parent)

    result = pipelines.enhancement.run(target, str(other), force=True)

    assert result.stack_path == str(other)
    assert saved == []


def make_pipelines(saved: list[int], monkeypatch: pytest.MonkeyPatch) -> ProcessingPipelines:
    """Build pipelines whose job slot and target catalog are fakes.

    Parameters
    ----------
    saved : `list` [`int`]
        Gets one entry each time the catalog is saved.
    monkeypatch : `pytest.MonkeyPatch`
        The test's patcher, which replaces the job slot.

    Returns
    -------
    pipelines : `ProcessingPipelines`
        The object under test.
    """
    from astrometricslib.foundation.storage import process_locks

    monkeypatch.setattr(process_locks, "acquire_resource_slot", lambda *_args, **_kwargs: nullcontext())
    config = SimpleNamespace(get_max_concurrent_jobs=lambda: 1)
    return ProcessingPipelines(
        config, SimpleNamespace(), targets=SimpleNamespace(_save=lambda: saved.append(1), _config=config)
    )


def test_the_method_checks_its_inputs_and_saves_the_target(
    stacked: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bad inputs are refused, and the target is not saved."""
    saved: list[int] = []
    pipelines = make_pipelines(saved, monkeypatch)
    target = make_target(stacked)
    with pytest.raises(InvalidArgumentError, match="between 0 and 1"):
        pipelines.enhancement.run(target, str(stacked), EnhancementSettings(denoise_strength=1.5))
    with pytest.raises(InvalidArgumentError, match="between 1 and 100000"):
        pipelines.enhancement.run(target, str(stacked), EnhancementSettings(starnet=True, star_stretch=0.5))
    assert saved == []

    seen = fake_preview(monkeypatch)
    result = pipelines.enhancement.run(
        target, str(stacked), EnhancementSettings(denoise=False, denoise_strength=0.4, star_toning=True)
    )

    assert seen == [PreviewSettings(denoise=False, denoise_strength=0.4, star_toning=True)]
    assert result.kept_unchanged is False
    assert saved == []


def test_an_up_to_date_picture_is_kept_unless_forced(stacked: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A picture newer than its stack is kept; ``force`` makes it again."""
    saved: list[int] = []
    pipelines = make_pipelines(saved, monkeypatch)
    seen = fake_preview(monkeypatch)
    target = make_target(stacked)
    picture = Path(preview_path_for(str(stacked)))
    os.utime(stacked, (1_000_000, 1_000_000))
    os.utime(picture, (2_000_000, 2_000_000))

    kept = pipelines.enhancement.run(target, str(stacked))

    assert kept.kept_unchanged is True
    assert kept.preview_path == str(picture)
    assert seen == []

    remade = pipelines.enhancement.run(target, str(stacked), force=True)

    assert remade.kept_unchanged is False
    assert seen == [PreviewSettings()]


def test_a_picture_older_than_its_stack_is_made_again(stacked: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A new stack beside an old picture gets a new picture unforced."""
    saved: list[int] = []
    pipelines = make_pipelines(saved, monkeypatch)
    seen = fake_preview(monkeypatch)
    os.utime(Path(preview_path_for(str(stacked))), (1_000_000, 1_000_000))
    os.utime(stacked, (2_000_000, 2_000_000))

    result = pipelines.enhancement.run(make_target(stacked), str(stacked))

    assert result.kept_unchanged is False
    assert seen == [PreviewSettings()]


def test_a_run_without_a_stack_is_refused(stacked: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``enhancement.run`` needs a stack of the target and refuses others."""
    pipelines = make_pipelines([], monkeypatch)
    seen = fake_preview(monkeypatch)
    target = make_target(stacked)

    with pytest.raises(TypeError, match="stack"):
        pipelines.enhancement.run(target)  # type: ignore[call-arg]
    with pytest.raises(InvalidArgumentError, match="needs a stack"):
        pipelines.enhancement.run(target, "")
    with pytest.raises(InvalidArgumentError, match="is not a stack"):
        pipelines.enhancement.run(target, "/elsewhere/X.fits", force=True)
    assert seen == []
