"""Purpose: Test the driver that adds to the simulated mount.

Description: The INDI server is played by text: what it would send goes in,
and what the driver would send comes out.
"""

import io
import xml.etree.ElementTree as ElementTree
from types import SimpleNamespace

import pytest

from simulator import mount_extras

MOUNT = "Star Adventurer GTi"
ASK = '<getProperties version="1.7"/>'
PLACE = (
    f'<newNumberVector device="{MOUNT}" name="EQUATORIAL_PE">'
    '<oneNumber name="RA_PE">\n5.25000000\n</oneNumber>'
    '<oneNumber name="DEC_PE">\n-12.50000000\n</oneNumber></newNumberVector>'
)
SLEW = f'<newNumberVector device="{MOUNT}" name="EQUATORIAL_EOD_COORD"/>'
OTHER = '<getProperties version="1.7" device="Guide Simulator"/>'


def run(monkeypatch: pytest.MonkeyPatch, *chunks: bytes) -> list[ElementTree.Element]:
    """Run the driver on what the server sends.

    Returns
    -------
    sent : `list` [`xml.etree.ElementTree.Element`]
        What it answers.
    """
    given = iter(chunks)
    out = io.StringIO()
    reader = SimpleNamespace(read1=lambda _size: next(given, b""))
    monkeypatch.setattr(mount_extras.sys, "stdin", SimpleNamespace(buffer=reader))
    monkeypatch.setattr(mount_extras.sys, "stdout", out)
    assert mount_extras.main(["--device", MOUNT]) == 0
    return list(ElementTree.fromstring(f"<all>{out.getvalue()}</all>"))


def test_a_written_place_comes_back_for_the_cameras(monkeypatch: pytest.MonkeyPatch) -> None:
    """In pieces, among what is meant for the mount's own driver."""
    stream = f"{ASK}{OTHER}{SLEW}{PLACE}".encode()

    definition, report = run(monkeypatch, stream[:30], stream[30:200], stream[200:])

    assert (definition.tag, definition.get("device"), definition.get("name")) == (
        "defNumberVector",
        MOUNT,
        "EQUATORIAL_PE",
    )
    # The cameras use a place only when the property is in order.
    assert (report.tag, report.get("state")) == ("setNumberVector", "Ok")
    assert [(number.get("name"), float(number.text)) for number in report] == [
        ("RA_PE", 5.25),
        ("DEC_PE", -12.5),
    ]


def test_the_polar_error_is_sent_as_not_a_number() -> None:
    """For both directions, as the real mount did."""
    sent: list[str] = []

    mount_extras.MountExtras(MOUNT, sent.append).report_polar_nan()

    report = ElementTree.fromstring(sent[0])
    assert report.get("name") == "SYNCPOLARALIGN"
    assert [number.text for number in report] == ["nan", "nan"]
