"""Purpose: Test what is kept of the telescope's own options."""

from pathlib import Path

import pytest

from wayfindinglib.data_access.telescope_options import FlipOption, read_flip_option, write_flip_option


def test_the_last_option_read_is_kept(tmp_path: Path) -> None:
    """Ten degrees past the meridian are 40 minutes."""
    assert read_flip_option(tmp_path) is None

    for option in (FlipOption(is_on=True, offset_deg=10.0), FlipOption(is_on=False, offset_deg=1.0)):
        write_flip_option(tmp_path, option)
        assert read_flip_option(tmp_path) == option

    assert FlipOption(is_on=True, offset_deg=10.0).delay_min == pytest.approx(40.0)


@pytest.mark.parametrize("text", ["", "{}", '{"meridian_flip": {"is_on": true, "offset_deg": NaN}}', "[1]"])
def test_a_damaged_file_counts_as_none(tmp_path: Path, text: str) -> None:
    """The app's own setting is then used."""
    (tmp_path / "telescope_options.json").write_text(text, encoding="utf-8")

    assert read_flip_option(tmp_path) is None
