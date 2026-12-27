"""Purpose: Test how a filter's name in a header is read.

Description: Capture programs spell the same filter in many ways. A name must
give its filter, and a name that only holds a filter's letter must not.
"""

import pytest

from astrometricslib._internal.drivers.filter_detection import get_filter_type
from astrometricslib.foundation.enums import FilterType


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("L", FilterType.L),
        ("Lum", FilterType.L),
        ("Luminance", FilterType.L),
        ("R", FilterType.R),
        ("Red", FilterType.R),
        ("Green", FilterType.G),
        ("Blue", FilterType.B),
        ("H_Alpha", FilterType.Ha),
        ("H-Alpha", FilterType.Ha),
        ("Ha", FilterType.Ha),
        ("OIII", FilterType.OIII),
        ("SPEC", FilterType.SPEC),
        ("Star Analyzer 200", FilterType.SPEC),
        ("Baader L", FilterType.L),
        # These hold an L or an R, but name no filter that is known.
        ("LPR", FilterType.NONE),
        ("Clear", FilterType.NONE),
        ("UV/IR", FilterType.NONE),
        ("Blank", FilterType.NONE),
        ("Dark", FilterType.NONE),
        ("", FilterType.NONE),
    ],
)
def test_a_filter_name_gives_its_filter(name: str, expected: FilterType) -> None:
    """A whole name or a word of it counts, a letter inside a word does not."""
    assert get_filter_type({"FILTER": name}) is expected
