"""Tests for the shared field-object catalog.

They cover the query, the cleaning and the group members, with fake SIMBAD
tables and a fake SIMBAD driver, so they run offline.
"""

import logging
from pathlib import Path

import numpy as np
import pytest
from astropy.table import Table

from astrometricslib._internal.drivers.local_catalogs import openngc_objects
from astrometricslib._internal.drivers.local_catalogs.test.test_openngc_objects import HEADER, row
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.models.processing_results import BrightObjectChoice
from astrometricslib.pipelines.shared import field_object_catalog, optional_catalogs
from astrometricslib.pipelines.shared.field_object_catalog import (
    FIELD_COMMON_NAME_PATTERNS,
    MEMBER_TYPES,
    MENU_COMMON_NAME_PATTERNS,
    FieldObjectCandidate,
    build_footprint_query,
    candidates_from_table,
    clean_field_objects,
    common_name_rank,
    find_field_candidates,
    offline_field_objects_available,
    query_group_members,
)
from astrometricslib.pipelines.stacking.post_processing.bright_object_choices import clean_candidates
from astrometricslib.test.synthetic.fake_simbad import FakeSimbad
from astrometricslib.test.synthetic.sky_map import tan_sky_map

SIZE = 200
SCALE_ARCSEC = 10.0
CENTER_RA = 350.0
CENTER_DEC = 61.0


def candidate(
    name: str,
    object_type: str,
    axis: float | None,
    offset: float = 0.0,
    object_id: int | None = None,
) -> FieldObjectCandidate:
    """Build one candidate at ``offset`` degrees of declination.

    Returns
    -------
    candidate : `FieldObjectCandidate`
        The candidate.
    """
    choice = BrightObjectChoice(
        simbad_id=name,
        object_type=object_type,
        category="galaxy" if object_type in ("G", "GrG", "CGG", "LIN") else "nebula",
        ra_deg=10.0,
        dec_deg=41.0 + offset,
        major_axis_arcmin=axis,
    )
    return FieldObjectCandidate(distance=offset, object_id=object_id, choice=choice)


def test_the_shared_step_has_no_cap() -> None:
    """Twenty named galaxies all stay, where the menu keeps five."""
    candidates = [candidate(f"NGC {number}", "G", 5.0, offset=0.5 * number) for number in range(1, 21)]
    assert len(clean_field_objects(candidates, {})) == 20
    assert len(clean_candidates(candidates, {})) == 5


def test_the_shared_step_applies_no_menu_size_limit() -> None:
    """A tiny object and a frame-sized one stay in the shared step."""
    candidates = [candidate("NGC 1", "G", 0.5), candidate("NGC 2", "G", 200.0, offset=5.0)]
    names = [kept.choice.simbad_id for kept in clean_field_objects(candidates, {})]
    assert names == ["NGC 1", "NGC 2"]
    assert clean_candidates(candidates, {}, frame_short_side_arcmin=96.0) == []


def test_groups_are_kept_and_are_never_containers() -> None:
    """A group stays; its members are not dropped for lying inside it."""
    group = candidate("HCG 92", "CGG", 10.0)
    member = candidate("NGC 7318", "G", 1.5, offset=0.01)
    kept = [entry.choice.simbad_id for entry in clean_field_objects([group, member], {})]
    assert kept == ["HCG 92", "NGC 7318"]
    # The same HII region inside a group is kept; inside a galaxy it is a part.
    region = candidate("NGC 7318 HII", "HII", 1.5, offset=0.01)
    kept = [entry.choice.simbad_id for entry in clean_field_objects([group, region], {0: "NGC 1"})]
    assert kept == ["HCG 92", "NGC 7318 HII"]


def test_the_labels_keep_a_galaxy_inside_a_galaxy_and_the_menu_does_not() -> None:
    """NGC 7335 in NGC 7331's outline stays in the labels, not the menu."""
    big = candidate("NGC 7331", "G", 10.5)
    inside = candidate("NGC 7335", "G", 1.3, offset=0.04)
    labels = [entry.choice.simbad_id for entry in clean_field_objects([big, inside], {})]
    assert labels == ["NGC 7331", "NGC 7335"]
    assert [choice.simbad_id for choice in clean_candidates([big, inside], {})] == ["NGC 7331"]


def test_the_labels_drop_hii_regions_and_knots_inside_a_galaxy() -> None:
    """An M 31-like field: M 32 and M 110 stay, HII regions and knots go."""
    galaxy = candidate("M 31", "G", 190.0)
    companions = [
        candidate("M 32", "G", 8.7, offset=0.4),
        candidate("M 110", "G", 21.9, offset=0.6),
        candidate("UGC 1", "G", 0.9, offset=0.2),
    ]
    parts = [
        candidate("NGC 206", "HII", 2.0, offset=0.3, object_id=7),
        candidate("[XYZ] knot 1", "HII", 1.5, offset=0.5),
        candidate("[XYZ] neb 2", "EmO", 2.5, offset=0.7),
    ]
    kept = [entry.choice.simbad_id for entry in clean_field_objects([galaxy, *companions, *parts], {})]
    assert kept == ["M 31", "M 32", "M 110", "UGC 1"]


def test_the_labels_drop_small_nebulae_inside_a_larger_nebula() -> None:
    """A big nebula hides its small sub-regions; a galaxy behind it stays."""
    nebula = candidate("NGC 7000", "HII", 120.0)
    region = candidate("NGC 6997", "HII", 2.0, offset=0.2)
    knot = candidate("[XYZ] neb 3", "EmO", 1.5, offset=0.3)
    background_galaxy = candidate("UGC 2", "G", 1.0, offset=0.4)
    kept = [
        entry.choice.simbad_id for entry in clean_field_objects([nebula, region, knot, background_galaxy], {})
    ]
    assert kept == ["NGC 7000", "UGC 2"]


def test_the_menu_keeps_dropping_small_objects_inside_a_larger_one() -> None:
    """The menu still drops a small object inside any larger listed object."""
    nebula = candidate("NGC 7000", "HII", 120.0)
    knot = candidate("NGC 6997", "HII", 2.0, offset=0.2)
    galaxy = candidate("NGC 1", "G", 10.0, offset=3.0)
    companion = candidate("NGC 2", "G", 1.5, offset=3.01)
    names = [choice.simbad_id for choice in clean_candidates([nebula, knot, galaxy, companion], {})]
    assert names == ["NGC 7000", "NGC 1"]


def test_the_labels_keep_only_named_groups() -> None:
    """A proper name, HCG or Arp keeps a group; a survey group goes."""
    candidates = [
        candidate("NAME Stephan's Quintet", "CGG", 3.2),
        candidate("[CHM2007] HDC 1198", "GrG", 44.0, offset=0.1, object_id=2),
        candidate("[CHM2007] LDC 1530", "GrG", 108.0, offset=0.2, object_id=3),
        candidate("[XYZ2010] 12", "CGG", 2.0, offset=0.3, object_id=4),
        candidate("Arp 319", "GrG", 4.0, offset=0.4),
        candidate("[T2015] 88", "GrG", 9.0, offset=0.5, object_id=6),
    ]
    kept = clean_field_objects(candidates, {4: "HCG 55", 6: "NGC 7331"})
    assert [entry.display_name for entry in kept] == ["Stephan's Quintet", "HCG 55", "Arp 319"]


def test_the_menu_does_not_list_groups() -> None:
    """The menu keeps today's type set: a group of galaxies is left out."""
    group = candidate("HCG 92", "CGG", 10.0)
    assert clean_candidates([group], {}) == []


def test_hcg_and_arp_are_common_names_for_the_shared_step_only() -> None:
    """HCG and Arp are common names in the shared step, not the menu."""
    assert common_name_rank("HCG  92B", FIELD_COMMON_NAME_PATTERNS) is not None
    assert common_name_rank("Arp  319", FIELD_COMMON_NAME_PATTERNS) is not None
    assert common_name_rank("HCG  92B", MENU_COMMON_NAME_PATTERNS) is None
    assert common_name_rank("NGC  7331", MENU_COMMON_NAME_PATTERNS) == 1
    unnamed_size = candidate("HCG 92B", "G", 2.0)
    assert [kept.common_name for kept in clean_field_objects([unnamed_size], {})] == ["HCG 92B"]


def test_the_shared_step_drops_candidates_and_infrared_names() -> None:
    """The "?" type rule and the infrared-name rule still apply."""
    candidates = [
        candidate("NGC 5", "PN?", 5.0),
        candidate("WISE G012.3", "HII", 5.0, offset=1.0),
        candidate("NGC 6", "HII", 5.0, offset=2.0),
    ]
    assert [kept.choice.simbad_id for kept in clean_field_objects(candidates, {})] == ["NGC 6"]


def test_a_possible_active_galaxy_is_kept_as_a_galaxy() -> None:
    """An "AG?" object is kept: its "?" doubts the nucleus, not the galaxy.

    NGC 7320C by Stephan's Quintet has this type; a "G?" candidate is still
    dropped.
    """
    candidates = [
        candidate("NGC 7320C", "AG?", 0.343),
        candidate("NGC 7", "G?", 5.0, offset=1.0),
    ]
    assert [kept.choice.simbad_id for kept in clean_field_objects(candidates, {})] == ["NGC 7320C"]
    assert "AG?" in MEMBER_TYPES


def test_the_row_model_carries_the_shape_and_flags_an_assumed_one() -> None:
    """Shape columns are read; a missing one sets the assumed flag."""
    wcs = tan_sky_map(
        CENTER_RA, CENTER_DEC, (SIZE / 2 + 0.5, SIZE / 2 + 0.5), degrees_per_pixel=SCALE_ARCSEC / 3600.0
    )
    table = Table({
        "main_id": ["NGC 1", "NGC 2"],
        "ra": [CENTER_RA, CENTER_RA + 0.01],
        "dec": [CENTER_DEC, CENTER_DEC],
        "otype": ["G", "G"],
        "major_axis": [10.0, 4.0],
        "minor_axis": np.ma.masked_invalid([3.0, np.nan]),
        "angle": np.ma.masked_invalid([170.0, 40.0]),
        "size_band": ["I", "V"],
        "size_quality": ["A", "C"],
    })
    first, second = candidates_from_table(table, wcs, SIZE, SIZE)
    assert (first.minor_axis_arcmin, first.position_angle_deg) == (3.0, 170.0)
    assert (first.size_band, first.size_quality, first.shape_assumed) == ("I", "A", False)
    assert second.minor_axis_arcmin is None
    assert second.shape_assumed is True


def test_an_older_answer_without_shape_columns_reads_as_assumed() -> None:
    """A table with no shape columns reads, with the shape assumed."""
    wcs = tan_sky_map(
        CENTER_RA, CENTER_DEC, (SIZE / 2 + 0.5, SIZE / 2 + 0.5), degrees_per_pixel=SCALE_ARCSEC / 3600.0
    )
    table = Table({
        "main_id": ["NGC 1"],
        "ra": [CENTER_RA],
        "dec": [CENTER_DEC],
        "otype": ["G"],
        "major_axis": [10.0],
    })
    (only,) = candidates_from_table(table, wcs, SIZE, SIZE)
    assert only.shape_assumed is True
    assert only.size_band is None


def test_the_footprint_query_asks_for_the_shape_columns() -> None:
    """The query selects the minor axis, angle, band and quality."""
    query = build_footprint_query(350.0, 61.0, 0.5)
    for column in ("galdim_minaxis", "galdim_angle", "galdim_wavelength", "galdim_qual"):
        assert f"basic.{column}" in query


def test_group_members_come_from_one_hierarchy_question() -> None:
    """One h_link question covers every group; members come back by group."""
    answer = Table({
        "group_id": ["HCG 92", "HCG 92", "NGC 7331 group"],
        "member_id": ["NGC 7317", "NGC 7318A", "NGC 7331"],
        "member_type": ["G", "G", "G"],
    })
    simbad = FakeSimbad(region=None, tap=answer)
    groups = [candidate("HCG 92", "CGG", 10.0, object_id=11), candidate("Other", "GrG", 30.0, object_id=12)]
    result = query_group_members(simbad, groups)
    assert result.members == {"HCG 92": ["NGC 7317", "NGC 7318A"], "NGC 7331 group": ["NGC 7331"]}
    assert result.message is None
    assert len(simbad.tap_calls) == 1
    assert "h_link" in simbad.tap_calls[0]
    assert "IN (11, 12)" in simbad.tap_calls[0]


def test_group_members_with_no_group_ask_nothing() -> None:
    """No group object number means no question."""
    simbad = FakeSimbad(region=None, tap=None)
    assert query_group_members(simbad, [candidate("HCG 92", "CGG", 10.0)]).members == {}
    assert simbad.tap_calls == []


def test_unreachable_simbad_gives_no_members_and_a_message() -> None:
    """A failed question is a status: no members, a reason, no exception."""
    simbad = FakeSimbad(region=None, tap=None, failure=ExternalServiceError("offline"))
    result = query_group_members(simbad, [candidate("HCG 92", "CGG", 10.0, object_id=11)])
    assert result.members == {}
    assert result.message is not None


def test_group_members_are_deduplicated_and_only_galaxies() -> None:
    """A real-shaped answer: repeats, HII children, a candidate, padded ids.

    NGC 7320C ("AG?", a galaxy that may have an active nucleus) is a member;
    a "G?" candidate is not.
    """
    rows = [
        ("NAME Stephan's Quintet", "NGC  7317", "G"),
        ("NAME Stephan's Quintet", "NGC  7319", "Sy2"),
        ("NAME Stephan's Quintet", "[A73] C1", "HII"),
        ("NAME Stephan's Quintet", "NGC  7317", "G"),
        ("NAME Stephan's Quintet", "NGC  7320C", "AG?"),
        ("NAME Stephan's Quintet", "[XYZ2001] 12", "G?"),
        ("NAME Stephan's Quintet", "[KAG2014] 10006", "HII"),
        ("NAME Stephan's Quintet", "NGC  7320", "G"),
        ("NAME Stephan's Quintet", "NGC  7319", "Sy2"),
    ]
    answer = Table(rows=rows, names=("group_id", "member_id", "member_type"))
    simbad = FakeSimbad(region=None, tap=answer)
    group = candidate("NAME Stephan's Quintet", "CGG", 3.2, object_id=5)
    result = query_group_members(simbad, [group])
    assert result.members == {"NAME Stephan's Quintet": ["NGC 7317", "NGC 7319", "NGC 7320C", "NGC 7320"]}
    assert "otype AS member_type" in simbad.tap_calls[0]


def test_display_names_collapse_spaces_and_drop_the_name_prefix() -> None:
    """A proper-named group shows its name; others show a tidy catalog id."""
    group = candidate("NAME Stephan's Quintet", "CGG", 3.2)
    galaxy = candidate("NGC  7331", "G", 10.0, offset=3.0)
    kept = clean_field_objects([group, galaxy], {})
    assert [entry.display_name for entry in kept] == ["Stephan's Quintet", "NGC 7331"]
    named = clean_field_objects([galaxy], {0: "NGC 7331"})
    assert named[0].display_name == "NGC 7331"


def _write_openngc(folder: Path, *lines: str) -> None:
    """Write an OpenNGC fixture into a catalogs folder.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    *lines : `str`
        The data rows (see `row` of the OpenNGC reader tests).
    """
    path = folder / openngc_objects.OPENNGC_RELATIVE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([HEADER, *lines]) + "\n", encoding="utf-8")


def _field_wcs() -> object:
    """Give the plate solution of the test field.

    Returns
    -------
    wcs : `astropy.wcs.WCS`
        A SIZE by SIZE pixel field at the test center.
    """
    return tan_sky_map(
        CENTER_RA, CENTER_DEC, (SIZE / 2 + 0.5, SIZE / 2 + 0.5), degrees_per_pixel=SCALE_ARCSEC / 3600.0
    )


def _simbad_rows(*entries: tuple[int, str, float, float, str, float | None]) -> Table:
    """Build a SIMBAD-like footprint table.

    Parameters
    ----------
    *entries : `tuple`
        Object number, name, right ascension, declination, type code and
        major axis.

    Returns
    -------
    table : `astropy.table.Table`
        The table.
    """
    return Table({
        "oid": [entry[0] for entry in entries],
        "main_id": [entry[1] for entry in entries],
        "ra": [entry[2] for entry in entries],
        "dec": [entry[3] for entry in entries],
        "otype": [entry[4] for entry in entries],
        "major_axis": np.ma.masked_invalid([np.nan if entry[5] is None else entry[5] for entry in entries]),
    })


def _sexagesimal(ra_deg: float, dec_deg: float) -> tuple[str, str]:
    """Write a position the way OpenNGC does.

    Parameters
    ----------
    ra_deg, dec_deg : `float`
        The position in degrees.

    Returns
    -------
    ra, dec : `tuple` [`str`, `str`]
        ``hh:mm:ss.ss`` and ``+dd:mm:ss.s``.
    """
    hours = ra_deg / 15.0
    hour, minute = int(hours), int((hours % 1) * 60)
    second = ((hours % 1) * 60 % 1) * 60
    degrees, arcminutes = int(dec_deg), int((dec_deg % 1) * 60)
    arcseconds = ((dec_deg % 1) * 60 % 1) * 60
    return f"{hour:02d}:{minute:02d}:{second:05.2f}", f"+{degrees:02d}:{arcminutes:02d}:{arcseconds:04.1f}"


def _circle() -> tuple[float, float, float]:
    """Give the circle that holds the test field.

    Returns
    -------
    circle : `tuple` [`float`, `float`, `float`]
        Right ascension, declination and radius in degrees.
    """
    return CENTER_RA, CENTER_DEC, 0.5


def test_openngc_answers_alone_when_simbad_cannot_be_reached(tmp_path: Path) -> None:
    """OpenNGC objects list with a failed SIMBAD, and the result says so."""
    ra, dec = _sexagesimal(CENTER_RA, CENTER_DEC + 0.02)
    _write_openngc(tmp_path, row(Name="NGC7331", Type="G", RA=ra, Dec=dec, MajAx="10.2", V_Mag="9.5"))
    simbad = FakeSimbad(region=None, tap=None, failure=ExternalServiceError("down"))
    found = find_field_candidates(simbad, _field_wcs(), SIZE, SIZE, _circle(), catalogs_folder=tmp_path)
    assert found.answered and found.openngc_reached and not found.simbad_reached
    assert [(c.choice.simbad_id, c.source) for c in found.candidates] == [("NGC 7331", "OpenNGC")]
    cleaned = clean_field_objects(found.candidates, found.common_names)
    assert [c.display_name for c in cleaned] == ["NGC 7331"] and cleaned[0].source == "OpenNGC"
    assert offline_field_objects_available(tmp_path)


def test_an_openngc_reader_failure_is_skipped_and_simbad_still_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A broken OpenNGC file costs only its objects."""
    optional_catalogs.forget_failed_catalogs()

    def broken(folder: object) -> None:
        raise ValueError("NGC.csv is damaged")

    monkeypatch.setattr(field_object_catalog, "get_openngc_catalog", broken)
    simbad = FakeSimbad(region=None, tap=None, failure=ExternalServiceError("down"))
    with caplog.at_level(logging.WARNING):
        found = find_field_candidates(simbad, _field_wcs(), SIZE, SIZE, _circle(), catalogs_folder=tmp_path)
        assert not offline_field_objects_available(tmp_path)
    optional_catalogs.forget_failed_catalogs()
    assert found.candidates == [] and not found.openngc_reached
    assert any("OpenNGC catalog could not be read" in record.message for record in caplog.records)


def test_nothing_answers_when_both_catalogs_fail(tmp_path: Path) -> None:
    """With no OpenNGC file and no SIMBAD, no catalog answered."""
    simbad = FakeSimbad(region=None, tap=None, failure=ExternalServiceError("down"))
    found = find_field_candidates(simbad, _field_wcs(), SIZE, SIZE, _circle(), catalogs_folder=tmp_path)
    assert not found.answered and found.candidates == []
    assert not offline_field_objects_available(tmp_path)


def test_a_simbad_row_matching_openngc_by_name_or_position_is_dropped(tmp_path: Path) -> None:
    """The same object is listed once; a SIMBAD-only object stays."""
    ra, dec = _sexagesimal(CENTER_RA, CENTER_DEC + 0.02)
    _write_openngc(tmp_path, row(Name="NGC7331", Type="G", RA=ra, Dec=dec, MajAx="10.0", V_Mag="9.5"))
    simbad = FakeSimbad(
        region=None,
        tap=lambda query: (
            None
            if "FROM ident" in query
            else _simbad_rows(
                (1, "NGC  7331", CENTER_RA + 0.3, CENTER_DEC, "G", 10.0),
                (2, "UGC 99999", CENTER_RA, CENTER_DEC + 0.02 + 1.0 / 3600.0, "G", 1.5),
                (3, "KUG 1234+567", CENTER_RA - 0.1, CENTER_DEC - 0.05, "G", 2.0),
                (4, "PGC 5", CENTER_RA, CENTER_DEC + 0.02 + 0.5 / 60.0, "HII", 0.5),
            )
        ),
    )
    found = find_field_candidates(simbad, _field_wcs(), SIZE, SIZE, _circle(), catalogs_folder=tmp_path)
    assert found.simbad_reached and found.openngc_reached
    assert {(c.choice.simbad_id, c.source) for c in found.candidates} == {
        ("NGC 7331", "OpenNGC"),
        ("KUG 1234+567", "SIMBAD"),
        ("PGC 5", "SIMBAD"),
    }


def test_a_simbad_group_replaces_the_openngc_group_so_its_members_can_be_asked(tmp_path: Path) -> None:
    """SIMBAD's group row stands in for OpenNGC's, with its object number."""
    ra, dec = _sexagesimal(CENTER_RA, CENTER_DEC)
    _write_openngc(
        tmp_path,
        row(Name="NGC7317", Type="GGroup", RA=ra, Dec=dec, MajAx="4", Common_names="Stephan's Quintet"),
    )
    simbad = FakeSimbad(
        region=None,
        tap=lambda query: (
            None
            if "FROM ident" in query
            else _simbad_rows((7, "NAME Stephan's Quintet", CENTER_RA, CENTER_DEC, "GrG", 4.0))
        ),
    )
    found = find_field_candidates(simbad, _field_wcs(), SIZE, SIZE, _circle(), catalogs_folder=tmp_path)
    assert [(c.object_id, c.source) for c in found.candidates] == [(7, "SIMBAD")]
