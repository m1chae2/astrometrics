"""Purpose: Tests of the backend's choice of the newest stack of a kind.

Description: The library's analysis runs name their stack. Until the screens
pass the stack on screen, a run the app starts without a choice takes the
newest stack of the right kind (`stack_kinds.newest_stack_path`). These tests
check the choice by each stack's stacking time, the split between image and
spectral stacks, and the fallback to the old recorded stack.
"""

from datetime import UTC, datetime, timedelta

from astrometricslib import Target
from astrometricslib.models.quality.quality_summary import StackQualitySummary
from astrometricslib.models.target import StackConfigurationResult
from backend.services.data.stack_kinds import find_stack, newest_stack_path, stack_listing

_MADE = datetime(2026, 12, 1, 22, 0, tzinfo=UTC)


def _stack(path: str, filter_name: str, made_at: datetime | None) -> StackConfigurationResult:
    """Build a stack entry with a stacking time.

    Parameters
    ----------
    path : `str`
        The stacked file.
    filter_name : `str`
        The filter the stack was shot through.
    made_at : `datetime` or `None`
        The ``created_at`` of its stacking summary, or `None` for none.

    Returns
    -------
    stack : `StackConfigurationResult`
        The entry.
    """
    stack = StackConfigurationResult(configuration_key=path, filter=filter_name, stacked_image=path)
    if made_at is not None:
        stack.quality.stacking = StackQualitySummary.model_construct(created_at=made_at)
    return stack


def test_the_newest_stack_of_each_kind_is_the_one_made_last() -> None:
    """Verify images and spectra are chosen apart, by their stacking times."""
    target = Target(id="Choice")
    target.stacks = [
        _stack("/lib/old.fits", "Luminance", _MADE),
        _stack("/lib/new.fits", "Red", _MADE + timedelta(hours=2)),
        _stack("/lib/spec_old.fits", "Star Analyzer 200", _MADE),
        _stack("/lib/spec_new.fits", "Star Analyzer 200", _MADE + timedelta(hours=1)),
        _stack("/lib/undated.fits", "Green", None),
    ]

    assert newest_stack_path(target, spectral=False) == "/lib/new.fits"
    assert newest_stack_path(target, spectral=True) == "/lib/spec_new.fits"


def test_a_target_with_no_entry_gives_its_old_recorded_stack() -> None:
    """Verify an older record still names a stack, and none gives `None`."""
    target = Target(id="Old")
    assert newest_stack_path(target, spectral=False) is None

    target.stacking.stacked_image = "/lib/old_main.fits"
    target.spectral_stacking.stacked_image = "/lib/old_spec.fits"

    assert newest_stack_path(target, spectral=False) == "/lib/old_main.fits"
    assert newest_stack_path(target, spectral=True) == "/lib/old_spec.fits"


def test_a_stack_is_found_by_its_file_and_listed_by_name() -> None:
    """Verify a stack is found by its file and listed by name."""
    target = Target(id="Choice")
    target.stacks = [_stack("/lib/a.fits", "Luminance", _MADE), _stack("/lib/b.fits", "Red", _MADE)]

    assert find_stack(target, "/lib/b.fits") is target.stacks[1]
    assert find_stack(target, "/lib/none.fits") is None
    assert stack_listing(target) == ["/lib/a.fits Luminance: /lib/a.fits", "/lib/b.fits Red: /lib/b.fits"]


def test_the_default_configurations_newest_stack_comes_first() -> None:
    """Verify the default configuration's stack beats a newer other stack."""
    target = Target(id="Default")
    older = _stack("/lib/default_old.fits", "Luminance", _MADE)
    older.configuration_id = "default"
    newer_default = _stack("/lib/default_new.fits", "Red", _MADE + timedelta(hours=1))
    newer_default.configuration_id = "default"
    other = _stack("/lib/other.fits", "Luminance", _MADE + timedelta(hours=5))
    other.configuration_id = "other"
    target.stacks = [older, newer_default, other]

    assert newest_stack_path(target, spectral=False) == "/lib/other.fits"
    assert newest_stack_path(target, spectral=False, default_configuration_id="default") == (
        "/lib/default_new.fits"
    )
    # A default with no stack of the kind falls back to the newest overall.
    assert newest_stack_path(target, spectral=False, default_configuration_id="missing") == "/lib/other.fits"
