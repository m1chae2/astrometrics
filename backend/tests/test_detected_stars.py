"""Purpose: Test the count of distinct stars the image stacks detected.

Description: Writes small saved identifications beside fake stacks and checks
the counting rules: a Gaia number is one star in any stack, detections with no
Gaia number are merged by sky position (also across the RA wrap) when they are
in different stacks, catalog-only stars and changed stacks are left out, and a
target scope counts only its own stacks.
"""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

from backend.services.data import detected_stars as module
from backend.services.data.detected_stars import DetectedStars, count_distinct_stars, identification_path


def _star(ra: float, dec: float, gaia: str | None = None, kind: str = "matched") -> dict[str, Any]:
    """Build one saved star.

    Parameters
    ----------
    ra, dec : `float`
        The sky position in degrees.
    gaia : `str`, optional
        The Gaia number, if a Gaia star matched.
    kind : `str`, optional
        ``matched``, ``unmatched`` or ``catalog_only``.

    Returns
    -------
    star : `dict`
        The saved star.
    """
    return {"ra_deg": ra, "dec_deg": dec, "gaia_source_id": gaia, "kind": kind}


def _write_stack(tmp_path: Path, name: str, stars: list[dict[str, Any]], stale: bool = False) -> str:
    """Write a fake stack and its saved identification.

    Parameters
    ----------
    tmp_path : `Path`
        The folder.
    name : `str`
        The stack's file name.
    stars : `list` [`dict`]
        The saved stars.
    stale : `bool`, optional
        Save the identification with a stamp that does not match the stack.

    Returns
    -------
    path : `str`
        The stack's path.
    """
    stack = tmp_path / name
    stack.write_bytes(b"stack")
    stamp = module._file_stamp(str(stack)) or [0, 0]
    if stale:
        stamp = [stamp[0] + 1, stamp[1]]
    record = {"version": 4, "stack_stamp": stamp, "identification": {"stars": stars}}
    Path(identification_path(str(stack))).write_text(json.dumps(record), encoding="utf-8")
    return str(stack)


def _reader(targets: dict[str, list[str]]) -> DetectedStars:
    """Build a reader over fake targets and their stack paths.

    Parameters
    ----------
    targets : `dict`
        Each target id with the paths of its stacks.

    Returns
    -------
    reader : `DetectedStars`
        The reader.
    """
    astrometrics = MagicMock()
    astrometrics.observatories.configurations.query.return_value = []
    entries = [
        SimpleNamespace(
            id=target_id,
            stacks=[
                SimpleNamespace(stacked_image=path, filter="Luminance", configuration_id=None)
                for path in paths
            ],
        )
        for target_id, paths in targets.items()
    ]
    astrometrics.targets.query.return_value = entries
    astrometrics.targets.get.side_effect = lambda name: next((e for e in entries if e.id == name), None)
    return DetectedStars(astrometrics)


def test_a_gaia_number_seen_in_two_stacks_counts_once(tmp_path: Path) -> None:
    """The same Gaia star in two targets' stacks is one star."""
    first = _write_stack(tmp_path, "a.fits", [_star(10, 20, "1"), _star(11, 20, "2")])
    second = _write_stack(tmp_path, "b.fits", [_star(10, 20, "1"), _star(12, 20, "3")])

    answer = _reader({"A": [first], "B": [second]}).read()

    assert answer["star_count"] == 3
    assert answer["stacks_without_identification"] == []


def test_detections_without_gaia_merge_by_position_across_stacks() -> None:
    """Unmatched detections 0.5 arcsecond apart in two stacks are one star."""
    one = ([], [], [], [10.0, 30.0], [20.0, 5.0])
    two = ([], [], [], [10.0 + 0.5 / 3600, 31.0], [20.0, 5.0])

    assert count_distinct_stars([one, two]) == 3


def test_position_matching_works_across_the_ra_wrap() -> None:
    """Detections either side of RA 0 and 0.7 arcsecond apart are one star."""
    one = ([], [], [], [359.9999], [0.0])
    two = ([], [], [], [0.0001], [0.0])

    assert count_distinct_stars([one, two]) == 1


def test_two_detections_of_one_stack_are_two_stars() -> None:
    """A close pair in one stack is two stars; a match elsewhere joins one."""
    pair = ([], [], [], [10.0, 10.0 + 1.0 / 3600], [20.0, 20.0])
    again = ([], [], [], [10.0], [20.0])

    assert count_distinct_stars([pair]) == 2
    assert count_distinct_stars([pair, again]) == 2


def test_a_detection_with_no_gaia_number_joins_a_gaia_detection_of_another_stack() -> None:
    """An unmatched detection on a star another stack numbered joins it."""
    numbered = (["1"], [10.0], [20.0], [], [])
    plain = ([], [], [], [10.0 + 1.0 / 3600, 40.0], [20.0, 20.0])

    assert count_distinct_stars([numbered, plain]) == 2


def test_catalog_only_stars_are_not_counted(tmp_path: Path) -> None:
    """A catalog star that no detection matched is not a detected star."""
    path = _write_stack(
        tmp_path,
        "a.fits",
        [_star(10, 20, "1"), _star(11, 20, kind="unmatched"), _star(12, 20, "9", "catalog_only")],
    )

    assert _reader({"A": [path]}).read()["star_count"] == 2


def test_scope_counts_only_that_targets_stacks_and_lists_missing_ones(
    tmp_path: Path,
) -> None:
    """A target scope counts its own stacks; a stale or missing file shows."""
    first = _write_stack(tmp_path, "a.fits", [_star(10, 20, "1"), _star(11, 20, "2")])
    second = _write_stack(tmp_path, "b.fits", [_star(10, 20, "1"), _star(12, 20, "3")])
    stale = _write_stack(tmp_path, "c.fits", [_star(13, 20, "4")], stale=True)
    bare = tmp_path / "d.fits"
    bare.write_bytes(b"x")
    reader = _reader({"A": [first, stale], "B": [second, str(bare)]})

    everything = reader.read()
    only_a = reader.read("A")
    only_b = reader.read("B")

    assert everything["star_count"] == 3
    assert (only_a["star_count"], only_b["star_count"]) == (2, 2)
    assert {item["stack"] for item in everything["stacks_without_identification"]} == {"c.fits", "d.fits"}


def test_a_set_of_targets_counts_a_star_the_stacks_share_once(tmp_path: Path) -> None:
    """A set reads only its targets' stacks and merges the stars they share."""
    first = _write_stack(tmp_path, "a.fits", [_star(10, 20, "1"), _star(11, 20, "2")])
    second = _write_stack(tmp_path, "b.fits", [_star(10, 20, "1"), _star(12, 20, "3")])
    third = _write_stack(tmp_path, "c.fits", [_star(40, 20, "9")])
    reader = _reader({"A": [first], "B": [second], "C": [third]})

    assert reader.read(target_ids=["B", "A"])["star_count"] == 3
    assert reader.read(target_ids=["A", "B", "C"])["star_count"] == 4
    assert reader.read(target_ids=[])["star_count"] == 0
    assert reader.read(target_ids=["Nowhere"])["star_count"] == 0


def test_a_stack_made_again_is_read_again(tmp_path: Path) -> None:
    """The kept answer is dropped when the stack's file changes."""
    path = _write_stack(tmp_path, "a.fits", [_star(10, 20, "1")])
    reader = _reader({"A": [path]})
    assert reader.read()["star_count"] == 1

    Path(path).write_bytes(b"a longer stack")
    _write_stack(tmp_path, "a.fits", [_star(10, 20, "1"), _star(11, 20, "2")])

    assert reader.read()["star_count"] == 2


def test_a_stack_identified_again_is_counted_again(tmp_path: Path) -> None:
    """A new star list for an unchanged stack gives a new count."""
    path = _write_stack(tmp_path, "a.fits", [_star(10, 20, "1")])
    reader = _reader({"A": [path]})
    assert reader.read()["star_count"] == 1

    saved = Path(identification_path(path))
    record = json.loads(saved.read_text(encoding="utf-8"))
    record["identification"]["stars"].append(_star(11, 20, "2"))
    saved.write_text(json.dumps(record), encoding="utf-8")

    assert reader.read()["star_count"] == 2
