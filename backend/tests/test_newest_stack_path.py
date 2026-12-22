"""Purpose: Tests of the backend's choice of the newest stack of a kind.

Description: The library's analysis runs name their stack. Until the screens
pass the stack on screen, a run the app starts without a choice takes the
newest stack of the right kind (`stack_kinds.newest_stack_path`). These tests
check the choice by each stack's stacking time, the split between image and
spectral stacks, and that an old record's main stack is not a stack.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

from astrometricslib import Target
from astrometricslib.exceptions import AstrometricsError
from astrometricslib.models.quality.quality_summary import StackQualitySummary
from astrometricslib.models.target import Stack
from backend.services.data.stack_kinds import (
    default_configuration_id,
    find_stack,
    known_configurations,
    newest_stack_path,
    stack_created_at,
    stack_listing,
)
from backend.tests.equipment_stand_in import make_configuration

_MADE = datetime(2026, 12, 1, 22, 0, tzinfo=UTC)


def _stack(path: str, filter_name: str, made_at: datetime | None) -> Stack:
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
    stack : `Stack`
        The entry.
    """
    stack = Stack(configuration_id=path, filter=filter_name, stacked_image=path)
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


def test_a_target_with_no_entry_has_no_newest_stack() -> None:
    """Verify an old record's main stack is not a stack."""
    target = Target.model_validate({
        "id": "Old",
        "stacking": {"stackedImage": "/lib/old_main.fits"},
        "spectralStacking": {"stackedImage": "/lib/old_spec.fits"},
    })

    assert newest_stack_path(target, spectral=False) is None
    assert newest_stack_path(target, spectral=True) is None


def test_a_stack_is_found_by_its_file_and_listed_by_name() -> None:
    """Verify a stack is found by its file and listed by name."""
    target = Target(id="Choice")
    target.stacks = [_stack("/lib/a.fits", "Luminance", _MADE), _stack("/lib/b.fits", "Red", _MADE)]

    assert find_stack(target, "/lib/b.fits") is target.stacks[1]
    assert find_stack(target, "/lib/none.fits") is None
    equipment = [make_configuration("/lib/a.fits", "ASI533", 405.0)]
    assert stack_listing(target, equipment) == [
        "ASI533@405mm Luminance: /lib/a.fits",
        "unknown setup Red: /lib/b.fits",
    ]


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


def test_a_stack_is_made_when_the_stacking_summary_says() -> None:
    """Verify `stack_created_at` gives the summary time, or `None`."""
    naive = _stack("/lib/naive.fits", "Luminance", datetime(2026, 12, 1, 22, 0))
    undated = _stack("/lib/undated.fits", "Luminance", None)

    assert stack_created_at(naive) == _MADE
    assert stack_created_at(undated) is None


def test_an_unreadable_library_gives_no_default_and_no_configurations() -> None:
    """Verify a failing library gives `None` and `[]`, not an error."""
    library = MagicMock()
    configurations = library.observatories.configurations
    configurations.get_default.side_effect = AstrometricsError("unreadable")
    configurations.query.side_effect = AstrometricsError("unreadable")

    assert default_configuration_id(library) is None
    assert known_configurations(library) == []
