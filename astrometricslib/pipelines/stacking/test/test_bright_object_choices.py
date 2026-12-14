"""Tests for the list of nebulae and galaxies in a stack's field.

A stand-in SIMBAD driver answers the query, so the tests need no network.
They check that objects outside the stack's pixels and objects of the wrong
kind are dropped, that the nearest to the center comes first, that a stack
with no plate solution says to run Astrometry first, that an unreachable
SIMBAD is a message, not an error, and that the list is saved beside the
stack and reused until the stack file changes.
"""

from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table

from astrometricslib._internal.drivers.cached_simbad_driver import CachedSimbadDriver
from astrometricslib.foundation.errors import ExternalServiceError, InvalidArgumentError
from astrometricslib.models.target import PreviewBrightObject, StackConfigurationResult, Target
from astrometricslib.pipelines.shared.stack_sidecar import write_stamped_record
from astrometricslib.pipelines.stacking.post_processing import bright_object_choices
from astrometricslib.pipelines.stacking.post_processing.bright_object_choices import (
    common_name_rank,
    fill_preview_bright_object,
    list_bright_object_choices,
    list_target_bright_objects,
)
from astrometricslib.test.synthetic.fake_simbad import FakeSimbad
from astrometricslib.test.synthetic.sky_map import tan_sky_map
from astrometricslib.utilities.stack_labels import (
    LABELS_FILE_VERSION,
    LABELS_STAMP_KEY,
    labels_path_for,
)

SIZE = 200
SCALE_ARCSEC = 10.0
CENTER_RA = 350.0
CENTER_DEC = 61.0


def fake_simbad(
    table: Table | None = None,
    failure: Exception | None = None,
    identifiers: Table | None = None,
) -> FakeSimbad:
    """Build a SIMBAD stand-in that answers the list's table questions.

    Parameters
    ----------
    table : `astropy.table.Table` or `None`, optional
        The rows a question about objects in the field returns.
    failure : `Exception`, optional
        An error every question raises instead.
    identifiers : `astropy.table.Table` or `None`, optional
        The rows a question about identifiers returns.

    Returns
    -------
    simbad : `FakeSimbad`
        The stand-in; its ``tap_calls`` list the questions asked.
    """
    return FakeSimbad(
        region=None,
        tap=lambda query: identifiers if "FROM ident" in query else table,
        failure=failure,
    )


def rows(*entries: tuple[str, float, float, str, float | None]) -> Table:
    """Build a SIMBAD-like table.

    Parameters
    ----------
    *entries : `tuple`
        Name, right ascension, declination, type code and major axis.

    Returns
    -------
    table : `astropy.table.Table`
        The table, with a masked major axis where the entry has none.
    """
    table = Table({
        "main_id": [entry[0] for entry in entries],
        "ra": [entry[1] for entry in entries],
        "dec": [entry[2] for entry in entries],
        "otype": [entry[3] for entry in entries],
        "major_axis": np.ma.masked_invalid([np.nan if entry[4] is None else entry[4] for entry in entries]),
    })
    return table


def rows_with_ids(*entries: tuple[int, str, float, float, str, float | None]) -> Table:
    """Build a SIMBAD-like table that also has object numbers.

    Parameters
    ----------
    *entries : `tuple`
        Object number, name, right ascension, declination, type code and
        major axis.

    Returns
    -------
    table : `astropy.table.Table`
        The table, with an ``oid`` column.
    """
    table = rows(*[entry[1:] for entry in entries])
    table["oid"] = [entry[0] for entry in entries]
    return table


def write_stack(path: Path, solved: bool = True) -> str:
    """Write a small stack, with or without a plate solution.

    Returns
    -------
    path : `str`
        The file's path.
    """
    header = fits.Header()
    if solved:
        wcs = tan_sky_map(
            CENTER_RA, CENTER_DEC, (SIZE / 2 + 0.5, SIZE / 2 + 0.5), degrees_per_pixel=SCALE_ARCSEC / 3600.0
        )
        header = wcs.to_header()
    fits.PrimaryHDU(np.zeros((SIZE, SIZE), dtype=np.float32), header=header).writeto(path)
    return str(path)


def test_the_list_keeps_nebulae_and_galaxies_inside_the_frame_nearest_the_center_first(
    tmp_path: Path,
) -> None:
    """Wrong kinds and off-picture objects go; the rest sort by distance."""
    offset = 0.2
    simbad = fake_simbad(
        rows(
            ("Far nebula", CENTER_RA, CENTER_DEC + offset, "HII", 10.0),
            ("Near nebula", CENTER_RA, CENTER_DEC + 0.02, "HII", 9.0),
            ("NGC 1", CENTER_RA + 0.3, CENTER_DEC, "G", None),
            ("Off the picture", CENTER_RA + 3.0, CENTER_DEC, "G", 5.0),
            ("A cluster", CENTER_RA, CENTER_DEC, "OpC", 20.0),
        )
    )
    result = list_bright_object_choices("M 52", write_stack(tmp_path / "stack.fits"), simbad)

    assert result.message is None
    by_name = {entry.simbad_id: entry for entry in result.objects}
    assert sorted(by_name) == ["Far nebula", "NGC 1", "Near nebula"]
    assert by_name["Near nebula"].category == "nebula"
    assert by_name["NGC 1"].category == "galaxy"
    assert by_name["NGC 1"].major_axis_arcmin is None
    assert "CIRCLE('ICRS'" in simbad.tap_calls[0]


def test_a_stack_without_a_plate_solution_says_to_run_astrometry_first(tmp_path: Path) -> None:
    """No solution means no list, and SIMBAD is not asked."""
    simbad = fake_simbad(rows())
    result = list_bright_object_choices("M 52", write_stack(tmp_path / "stack.fits", solved=False), simbad)

    assert result.objects == []
    assert result.message == "Run Astrometry first to list objects in the frame"
    assert simbad.tap_calls == []


def test_a_target_with_no_stack_gives_a_message(tmp_path: Path) -> None:
    """A missing stack file is a message, not an error."""
    result = list_bright_object_choices("M 52", str(tmp_path / "missing.fits"), fake_simbad())

    assert result.objects == []
    assert result.message == bright_object_choices.MESSAGE_NO_STACK


def test_simbad_out_of_reach_is_a_message_not_an_error(tmp_path: Path) -> None:
    """An unreachable service gives no objects and a plain message."""
    simbad = fake_simbad(failure=ExternalServiceError("down"))
    result = list_bright_object_choices("M 52", write_stack(tmp_path / "stack.fits"), simbad)

    assert result.objects == []
    assert result.message == bright_object_choices.MESSAGE_SIMBAD_UNREACHABLE


def test_the_list_is_stored_and_reused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A second call reads SIMBAD's stored answer; no question goes out."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    stack = write_stack(tmp_path / "stack.fits")
    fake = fake_simbad(rows(("Near nebula", CENTER_RA, CENTER_DEC, "HII", 9.0)))
    simbad = CachedSimbadDriver(fake)

    first = list_bright_object_choices("M 52", stack, simbad)
    asked = len(fake.tap_calls)
    second = list_bright_object_choices("M 52", stack, simbad)

    assert first.from_cache is False
    assert second.from_cache is True
    assert [entry.simbad_id for entry in second.objects] == ["Near nebula"]
    assert len(fake.tap_calls) == asked


def test_refresh_style_call_skips_the_stored_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With ``use_cache`` off, SIMBAD is asked though an answer is stored."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    stack = write_stack(tmp_path / "stack.fits")
    fake = fake_simbad(rows(("Near nebula", CENTER_RA, CENTER_DEC, "HII", 9.0)))
    simbad = CachedSimbadDriver(fake)
    list_bright_object_choices("M 52", stack, simbad)
    asked = len(fake.tap_calls)
    list_bright_object_choices("M 52", stack, simbad, use_cache=False)

    assert len(fake.tap_calls) > asked


def test_the_target_record_defaults_to_automatic_and_loads_without_the_field() -> None:
    """A target saved before the choice existed reads as Automatic."""
    assert Target(id="M 52").preview_bright_object.mode == "auto"
    loaded = Target.model_validate({"id": "M 52", "previewBrightObject": {"mode": "off"}})
    assert loaded.preview_bright_object == PreviewBrightObject(mode="off")
    with pytest.raises(ValueError, match="mode"):
        PreviewBrightObject(mode="sometimes")


def test_hii_regions_inside_a_galaxy_are_dropped_and_the_galaxy_takes_its_common_name(
    tmp_path: Path,
) -> None:
    """Sub-components go, a separate neighbor stays, names are common."""
    simbad = fake_simbad(
        rows_with_ids(
            (1, "NGC  7331", CENTER_RA, CENTER_DEC, "LIN", 10.5),
            (2, "[P98] 175", CENTER_RA + 0.01, CENTER_DEC + 0.01, "HII", None),
            (3, "[P98] 85", CENTER_RA - 0.02, CENTER_DEC, "HII", 0.5),
            (4, "Big cloud", CENTER_RA + 0.02, CENTER_DEC, "HII", 6.0),
            (5, "[ABB] tiny", CENTER_RA - 0.2, CENTER_DEC, "HII", 0.3),
            (6, "[ABB] big", CENTER_RA + 0.2, CENTER_DEC, "HII", 8.0),
            (7, "SH 2-162", CENTER_RA, CENTER_DEC - 0.2, "HII", None),
        ),
        identifiers=Table({
            "oidref": [1, 1, 7, 7],
            "id": ["NGC  7331", "UGC 12113", "Sh 2-162", "NAME Bubble Nebula"],
        }),
    )
    result = list_bright_object_choices("NGC 7331", write_stack(tmp_path / "stack.fits"), simbad)

    names = [entry.simbad_id for entry in result.objects]
    assert sorted(names) == sorted(["NGC 7331", "[ABB] big", "Sh 2-162"])


def test_the_best_common_name_wins_over_the_main_name() -> None:
    """Messier beats NGC, NGC beats Sh2, and an unknown catalog has no rank."""
    assert common_name_rank("M  52") == 0
    assert common_name_rank("NGC  7635") < common_name_rank("Sh 2-162")
    assert common_name_rank("[P98] 175") is None
    assert common_name_rank("NAME Bubble Nebula") is None


def test_the_bubble_gets_its_ngc_name(tmp_path: Path) -> None:
    """The main name is replaced by the best common identifier."""
    simbad = fake_simbad(
        rows_with_ids((9, "NAME Bubble Nebula", CENTER_RA, CENTER_DEC, "HII", 15.0)),
        identifiers=Table({"oidref": [9, 9, 9], "id": ["Sh 2-162", "NGC  7635", "LBN 548"]}),
    )
    result = list_bright_object_choices("M 52", write_stack(tmp_path / "s.fits"), simbad)

    assert [entry.simbad_id for entry in result.objects] == ["NGC 7635"]


def test_a_failed_identifier_question_keeps_the_main_names(tmp_path: Path) -> None:
    """Without identifiers the sized objects still list by their main names."""
    simbad = fake_simbad(rows_with_ids((9, "Some cloud", CENTER_RA, CENTER_DEC, "HII", 15.0)))
    result = list_bright_object_choices("M 52", write_stack(tmp_path / "s.fits"), simbad)

    assert [entry.simbad_id for entry in result.objects] == ["Some cloud"]


TWO_NEBULAE = (
    ("Far nebula", CENTER_RA, CENTER_DEC + 0.2, "HII", 10.0),
    ("Near nebula", CENTER_RA, CENTER_DEC + 0.02, "HII", 9.0),
)


def target_with_labels(tmp_path: Path, seen: list[str] | None) -> Target:
    """Make a target whose solved stack has a labels file.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        The folder for the stack.
    seen : `list` [`str`] or `None`
        The SIMBAD ids astrometry saw on the stack, or `None` for no labels
        file at all.

    Returns
    -------
    target : `Target`
        M 52 with the stack.
    """
    stack = write_stack(tmp_path / "stack.fits")
    if seen is not None:
        objects = [
            {
                "name": name,
                "simbad_id": name,
                "kind": "nebula",
                "x": 100.0,
                "y": 100.0,
                "major_axis_px": 30.0,
                "minor_axis_px": 30.0,
                "angle_deg": 0.0,
                "ra_deg": 11.5,
                "dec_deg": 22.5,
                "major_axis_arcmin": 4.5,
                "minor_axis_arcmin": 4.5,
            }
            for name in seen
        ]
        write_stamped_record(
            labels_path_for(stack),
            stack,
            LABELS_FILE_VERSION,
            LABELS_STAMP_KEY,
            {"object_search": {"status": "measured"}, "stars": [], "objects": objects},
        )
    target = Target(id="M 52")
    target.stacks.append(StackConfigurationResult(configuration_key="main", stacked_image=stack))
    return target


def test_the_menu_lists_only_the_seen_objects_once_astrometry_measured_them(tmp_path: Path) -> None:
    """A solved stack with objects in its labels hides the unseen ones."""
    target = target_with_labels(tmp_path, ["Near nebula"])

    result = list_target_bright_objects(target, fake_simbad(rows(*TWO_NEBULAE)))

    assert [entry.simbad_id for entry in result.objects] == ["Near nebula"]


def test_the_menu_is_unchanged_without_measured_objects(tmp_path: Path) -> None:
    """With no labels file the menu lists every candidate, as before."""
    target = target_with_labels(tmp_path, None)

    result = list_target_bright_objects(target, fake_simbad(rows(*TWO_NEBULAE)))

    assert sorted(entry.simbad_id for entry in result.objects) == ["Far nebula", "Near nebula"]


def test_a_name_alone_gets_its_position_and_size_from_the_stacks_seen_objects(tmp_path: Path) -> None:
    """The stack's saved object gives the position and the catalog size."""
    target = target_with_labels(tmp_path, ["Near nebula"])
    simbad = fake_simbad(rows(*TWO_NEBULAE))

    filled = fill_preview_bright_object(
        target, PreviewBrightObject(mode="object", simbad_id="Near nebula"), simbad
    )

    assert (filled.ra_deg, filled.dec_deg, filled.major_axis_arcmin) == (11.5, 22.5, 4.5)
    assert simbad.tap_calls == []


def test_a_name_alone_falls_back_to_the_menu_answer(tmp_path: Path) -> None:
    """With no labels file, SIMBAD's list gives the position and size."""
    target = target_with_labels(tmp_path, None)

    filled = fill_preview_bright_object(
        target,
        PreviewBrightObject(mode="object", simbad_id="Near nebula"),
        fake_simbad(rows(*TWO_NEBULAE)),
    )

    assert (filled.ra_deg, filled.dec_deg, filled.major_axis_arcmin) == (CENTER_RA, CENTER_DEC + 0.02, 9.0)


def test_an_unknown_name_alone_is_refused(tmp_path: Path) -> None:
    """A name neither the stacks nor the list know raises a plain error."""
    target = target_with_labels(tmp_path, None)

    with pytest.raises(InvalidArgumentError, match="Nowhere nebula"):
        fill_preview_bright_object(
            target,
            PreviewBrightObject(mode="object", simbad_id="Nowhere nebula"),
            fake_simbad(rows(*TWO_NEBULAE)),
        )


def test_a_choice_with_every_field_is_returned_as_it_is(tmp_path: Path) -> None:
    """The four-field call does no lookup."""
    simbad = fake_simbad(rows(*TWO_NEBULAE))
    full = PreviewBrightObject(mode="object", simbad_id="X", ra_deg=1.0, dec_deg=2.0, major_axis_arcmin=3.0)

    assert fill_preview_bright_object(target_with_labels(tmp_path, None), full, simbad) is full
    assert simbad.tap_calls == []
