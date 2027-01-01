"""Tests for the spectral-class helpers."""

import pytest

from astrometricslib.pipelines.shared.star_analysis import spectral_class_letter


@pytest.mark.parametrize(
    ("spectral_type", "letter"),
    [("G2V", "G"), ("r5", "C"), ("N", "C"), ("Unknown", ""), ("", ""), ("5", ""), ("D", "")],
)
def test_the_class_letter_follows_the_browser_rules(spectral_type: str, letter: str) -> None:
    """Carbon-star letters fold into C; unknown or odd types give no class."""
    assert spectral_class_letter(spectral_type) == letter
