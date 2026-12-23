"""Purpose: Check that the constellation lines load from their file."""

from backend.services.data.constellation_lines import read_constellation_lines


def test_the_constellation_lines_come_from_the_bundled_file() -> None:
    """Hundreds of lines load, with the fields the Planetarium reads."""
    lines = read_constellation_lines()
    assert len(lines) > 500
    assert {"Ori", "UMa"} <= {line["constellation"] for line in lines}
    assert set(lines[0]) == {"constellation", "ra1", "dec1", "ra2", "dec2"}
