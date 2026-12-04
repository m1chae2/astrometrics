"""Tests of the script that remakes color pictures of stacks.

It picks the stacks with a color JPEG, and puts the old picture back when
the color step does not make a new one.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from astrometricslib.pipelines.shared.stack_preview_path import (
    color_preview_fits_path_for,
    color_preview_path_for,
)
from astrometricslib.pipelines.stacking.post_processing.color_from_other_stack import ColorPreviewOutcome
from astrometricslib.scripts import remake_color_preview


def _target(name: str, stack: Path) -> SimpleNamespace:
    """Build a target whose imaging stack is ``stack``.

    Returns
    -------
    target : `SimpleNamespace`
        A stand-in with an id and one image stack.
    """
    return SimpleNamespace(
        id=name,
        stacks=[
            SimpleNamespace(
                stacked_image=str(stack),
                filter="Luminance",
                configuration_id=None,
                quality=SimpleNamespace(stacking=None),
            )
        ],
    )


def test_only_stacks_with_a_color_jpeg_are_picked(tmp_path: Path) -> None:
    """A stack with no color JPEG is left out; a FITS drops it if asked."""
    with_jpeg, with_both, without = (tmp_path / f"{name}.fits" for name in ("a", "b", "c"))
    for stack in (with_jpeg, with_both):
        Path(color_preview_path_for(str(stack))).write_bytes(b"jpeg")
    Path(color_preview_fits_path_for(str(with_both))).write_bytes(b"fits")
    targets = [_target("A", with_jpeg), _target("B", with_both), _target("C", without)]

    assert [t.id for t, _ in remake_color_preview.select_stacks(targets, None, False)] == ["A", "B"]
    assert [t.id for t, _ in remake_color_preview.select_stacks(targets, None, True)] == ["A"]
    assert [t.id for t, _ in remake_color_preview.select_stacks(targets, ["B"], False)] == ["B"]


def test_a_step_that_makes_nothing_puts_the_old_picture_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A skipped color step leaves the old picture in place."""
    stack = tmp_path / "a.fits"
    jpeg = Path(color_preview_path_for(str(stack)))
    jpeg.write_bytes(b"old")

    def skipped(target: object, stacked_path: str) -> ColorPreviewOutcome:
        """Stand in for a color step that removes the picture and makes none.

        Returns
        -------
        outcome : `ColorPreviewOutcome`
            A skip.
        """
        jpeg.unlink()
        return ColorPreviewOutcome(False, "no color stack")

    monkeypatch.setattr(remake_color_preview, "make_color_preview_for_target", skipped)
    target = _target("A", stack)

    assert remake_color_preview.remake_one(target, str(stack)) is False
    assert jpeg.read_bytes() == b"old"
