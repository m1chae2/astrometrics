"""Purpose: Test the kept names of the filter wheel."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from astrometricslib import FilterType
from wayfindinglib.data_access.telescope_options import (
    FlipOption,
    available_filters,
    filter_of_slot,
    read_flip_option,
    read_wheel_names,
    write_flip_option,
    write_wheel_names,
)


def _typed(text: str) -> SimpleNamespace:
    """Build settings with a typed filter list.

    Returns
    -------
    config : `~types.SimpleNamespace`
        The settings.
    """
    config = SimpleNamespace(app_config=MagicMock())
    config.app_config.get.return_value = text
    return config


def test_the_typed_list_serves_until_the_wheel_is_read(tmp_path: Path) -> None:
    """Then the wheel's own names do."""
    assert available_filters(tmp_path, _typed("L, SPEC")) == [FilterType.L, FilterType.SPEC]

    write_wheel_names(tmp_path, ["Red", "Clear", "Empty", "LPR", "H_Alpha"])

    assert available_filters(tmp_path, _typed("L, SPEC")) == [FilterType.R, FilterType.Ha]


def test_an_empty_answer_and_the_flip_option_change_nothing_else(tmp_path: Path) -> None:
    """The two values share a file."""
    write_wheel_names(tmp_path, ["L"])
    write_flip_option(tmp_path, FlipOption(is_on=True, offset_deg=2.0))
    write_wheel_names(tmp_path, [])

    assert read_wheel_names(tmp_path) == ["L"]
    assert read_flip_option(tmp_path) == FlipOption(is_on=True, offset_deg=2.0)


def test_a_clear_slot_is_no_filter() -> None:
    """Never Luminance; an unknown name is unknown."""
    assert filter_of_slot("Clear") is FilterType.NONE
    assert filter_of_slot("Luminance") is FilterType.L
    assert filter_of_slot("LPR") is None
