"""Purpose: Test the merge of the objects the library's image stacks show.

Description: Builds small fake targets and stacks, with objects given as the
stack's ``field_objects`` property would, and checks that one object seen on
several stacks is listed once, a group does not double-count its members,
spectral stacks are left out, stacks with no saved objects are listed, and the
pixel-frame angle is turned into a position angle on the sky.
"""

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from astropy.wcs import WCS

from backend.services.data import detected_field_objects as module
from backend.services.data.detected_field_objects import DetectedFieldObjects


def _object(name: str, kind: str = "galaxy", **changes: Any) -> SimpleNamespace:
    """Build one fake object as a stack's ``field_objects`` lists it.

    Parameters
    ----------
    name : `str`
        The object's name; its SIMBAD id is ``"* " + name``.
    kind : `str`, optional
        ``galaxy``, ``nebula`` or ``group``.
    **changes : `Any`
        Fields to set over the defaults.

    Returns
    -------
    object : `SimpleNamespace`
        The fake object.
    """
    values = {
        "name": name,
        "simbad_id": "* " + name,
        "category": kind,
        "x": 100.0,
        "y": 100.0,
        "angle_deg": 0.0,
        "ra_deg": 10.0,
        "dec_deg": 20.0,
        "major_axis_arcmin": 3.0,
        "minor_axis_arcmin": 1.5,
        "shape_assumed": False,
        "members": [],
    }
    values.update(changes)
    return SimpleNamespace(**values)


def _stack(path: str, objects: list[Any], filter_name: str = "Luminance") -> SimpleNamespace:
    """Build a fake stack entry whose file exists.

    Parameters
    ----------
    path : `str`
        The stack's file.
    objects : `list`
        What its ``field_objects`` gives.
    filter_name : `str`, optional
        The stack's filter.

    Returns
    -------
    stack : `SimpleNamespace`
        The fake stack, with no plate solution.
    """
    return SimpleNamespace(
        stacked_image=path, field_objects=objects, wcs=None, filter=filter_name, configuration_id=None
    )


def _reader(tmp_path: Any, targets: dict[str, list[tuple[str, list[Any], str]]]) -> DetectedFieldObjects:
    """Build a reader over fake targets.

    Parameters
    ----------
    tmp_path : `Path`
        A folder to put the stack files in.
    targets : `dict`
        For each target id, its stacks as ``(file name, objects, filter)``.

    Returns
    -------
    reader : `DetectedFieldObjects`
        The reader over a mock library.
    """
    astrometrics = MagicMock()
    astrometrics.observatories.configurations.query.return_value = []
    entries = []
    for target_id, stacks in targets.items():
        built = []
        for file_name, objects, filter_name in stacks:
            (tmp_path / file_name).write_bytes(b"x")
            built.append(_stack(str(tmp_path / file_name), objects, filter_name))
        entries.append(SimpleNamespace(id=target_id, stacks=built))
    astrometrics.targets.query.return_value = entries
    astrometrics.targets.get.side_effect = lambda name: next((e for e in entries if e.id == name), None)
    return DetectedFieldObjects(astrometrics)


def test_an_object_seen_on_two_stacks_is_listed_once_with_both_targets(tmp_path: Any) -> None:
    """One SIMBAD id on two targets is one galaxy that lists both."""
    shared = _object("NGC 7331")
    reader = _reader(
        tmp_path,
        {
            "NGC 7331": [("a.fits", [shared, _object("NGC 7335")], "Luminance")],
            "Stephan": [("b.fits", [shared], "Luminance")],
        },
    )

    answer = reader.read()

    assert [item["name"] for item in answer["objects"]] == ["NGC 7331", "NGC 7335"]
    assert answer["objects"][0]["seen_in"] == ["NGC 7331", "Stephan"]
    assert answer["galaxy_count"] == 2


def test_a_group_counts_apart_and_its_members_count_once_each(tmp_path: Any) -> None:
    """A group is no galaxy; a member listed as a galaxy counts once."""
    group = _object("Stephan's Quintet", "group", members=["NGC 7317", "NGC 7319"])
    reader = _reader(tmp_path, {"Q": [("q.fits", [group, _object("NGC 7319"), _object("NGC 7331")], "L")]})

    answer = reader.read()

    assert answer["group_count"] == 1
    assert answer["galaxy_count"] == 3
    assert answer["nebula_count"] == 0


def test_spectral_stacks_are_left_out_and_stacks_without_objects_are_listed(tmp_path: Any) -> None:
    """Only image stacks are read; one with no objects is reported."""
    reader = _reader(
        tmp_path,
        {
            "A": [("a.fits", [], "Luminance"), ("spec.fits", [_object("Hidden")], "Star Analyzer 200")],
            "B": [("b.fits", [_object("Seen")], "Luminance")],
        },
    )

    answer = reader.read()

    assert [item["name"] for item in answer["objects"]] == ["Seen"]
    assert answer["stacks_without_objects"] == [{"target_id": "A", "stack": "a.fits"}]


def test_a_known_shape_replaces_an_assumed_one(tmp_path: Any) -> None:
    """A stack that knows the shape beats one that assumed a circle."""
    assumed = _object("NGC 1", shape_assumed=True, minor_axis_arcmin=3.0)
    known = _object("NGC 1", minor_axis_arcmin=1.0)
    reader = _reader(tmp_path, {"A": [("a.fits", [assumed], "L")], "B": [("b.fits", [known], "L")]})

    item = reader.read()["objects"][0]

    assert item["shape_assumed"] is False
    assert item["minor_axis_arcmin"] == pytest.approx(1.0)


def test_one_target_can_be_read_alone(tmp_path: Any) -> None:
    """Giving a target id reads only that target's stacks."""
    reader = _reader(
        tmp_path,
        {"A": [("a.fits", [_object("One")], "L")], "B": [("b.fits", [_object("Two")], "L")]},
    )

    assert [item["name"] for item in reader.read("B")["objects"]] == ["Two"]
    assert reader.read("Missing")["objects"] == []


def test_a_stack_is_read_again_only_when_its_file_changes(tmp_path: Any) -> None:
    """The objects are kept per stack file until its size or time changes."""
    reader = _reader(tmp_path, {"A": [("a.fits", [_object("One")], "L")]})
    stack = reader._astrometrics.targets.query.return_value[0].stacks[0]
    reader.read()
    stack.field_objects = [_object("Changed")]

    assert [item["name"] for item in reader.read()["objects"]] == ["One"]

    (tmp_path / "a.fits").write_bytes(b"longer")

    assert [item["name"] for item in reader.read()["objects"]] == ["Changed"]


def _north_up_wcs() -> WCS:
    """Build a plate solution: north up, east left, 1 arcsecond a pixel.

    Returns
    -------
    wcs : `WCS`
        The solution.
    """
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [150.0, 0.0]
    wcs.wcs.crpix = [101.0, 101.0]
    wcs.wcs.cdelt = [-1.0 / 3600.0, 1.0 / 3600.0]
    return wcs


@pytest.mark.parametrize(
    ("pixel_angle", "sky_angle"),
    [(0.0, 90.0), (90.0, 0.0), (45.0, 135.0), (135.0, 45.0)],
)
def test_the_pixel_angle_becomes_a_position_angle_east_of_north(pixel_angle: float, sky_angle: float) -> None:
    """With north up and east left, +x is west and +y is north."""
    entry = _object("NGC 1", x=101.0, y=101.0, angle_deg=pixel_angle)

    angle = module._sky_position_angle(_north_up_wcs(), entry)

    assert angle == pytest.approx(sky_angle, abs=0.05)


def test_no_plate_solution_gives_no_position_angle() -> None:
    """Without a plate solution the angle is unknown."""
    assert module._sky_position_angle(None, _object("NGC 1")) is None
