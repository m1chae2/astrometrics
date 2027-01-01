"""Tests for the OpenNGC reader.

A small fixture in the real column layout stands in for the downloaded files,
so no test touches the network or the real catalogs folder.
"""

from pathlib import Path

import pytest

from astrometricslib._internal.drivers.local_catalogs import openngc_objects

HEADER = (
    "Name;Type;RA;Dec;Const;MajAx;MinAx;PosAng;B-Mag;V-Mag;J-Mag;H-Mag;K-Mag;SurfBr;Hubble;Pax;Pm-RA;Pm-Dec;"
    "RadVel;Redshift;Cstar U-Mag;Cstar B-Mag;Cstar V-Mag;M;NGC;IC;Cstar Names;Identifiers;Common names;"
    "NED notes;OpenNGC notes;Sources"
)


def row(**cells: str) -> str:
    """Write one fixture row in the real column order.

    Parameters
    ----------
    **cells : `str`
        The cells to fill, by column name with spaces and dashes written as
        underscores (``B_Mag``); the others are empty.

    Returns
    -------
    line : `str`
        The semicolon-separated row.
    """
    names = HEADER.split(";")
    return ";".join(cells.get(name.replace("-", "_").replace(" ", "_"), "") for name in names)


NGC_TEXT = "\n".join([
    HEADER,
    row(
        Name="NGC0224",
        Type="G",
        RA="00:42:44.35",
        Dec="+41:16:08.6",
        MajAx="177.83",
        MinAx="69.66",
        PosAng="35",
        B_Mag="4.36",
        V_Mag="3.44",
        M="031",
        Common_names="Andromeda Galaxy",
        Sources="Type:1|RA:1|Dec:1|Const:99|MajAx:3|MinAx:3|PosAng:3|B-Mag:3",
    ),
    row(
        Name="NGC7331",
        Type="G",
        RA="22:37:04.01",
        Dec="+34:24:55.9",
        MajAx="10.2",
        B_Mag="10.35",
        Sources="Type:1|RA:1|Dec:1|Const:99|MajAx:2",
    ),
    row(
        Name="NGC7317",
        Type="GGroup",
        RA="22:35:51.9",
        Dec="+33:56:41.0",
        Common_names="Stephan's Quintet",
        NED_notes='"HOLM 795H is a double star; the quoted semicolon must not split the row."',
        Sources="Type:1|RA:1|Dec:1|Const:99",
    ),
    row(Name="NGC5194", Type="GPair", RA="13:29:52.7", Dec="+47:11:43"),
    row(Name="NGC0001", Type="Dup", RA="00:07:15.8", Dec="+27:42:29"),
    row(Name="NGC0002", Type="NonEx", RA="00:07:16.0", Dec="+27:41:00"),
    row(Name="NGC0869", Type="OCl", RA="02:19:00", Dec="+57:07:42"),
    row(Name="IC1613", Type="G", RA="01:04:47.8", Dec="+02:07:04", MajAx="16.2", MinAx="14.5", PosAng="50"),
])

ADDENDUM_TEXT = "\n".join([
    HEADER,
    row(Name="M040", Type="**", RA="12:22:12.5", Dec="+58:04:59"),
    row(Name="M045", Type="Cl+N", RA="03:47:00", Dec="+24:07:00", MajAx="110", M="45"),
])


def _install(folder: Path) -> None:
    """Write the fixture files where the reader looks.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    """
    for relative_path, text in (
        (openngc_objects.OPENNGC_RELATIVE_PATH, NGC_TEXT),
        (openngc_objects.OPENNGC_ADDENDUM_RELATIVE_PATH, ADDENDUM_TEXT),
    ):
        path = folder / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def test_parse_keeps_nebulae_and_galaxies_with_simbad_style_codes_and_names() -> None:
    """Types map to codes; clusters, duplicates and non-existent rows go."""
    objects = {item.main_id: item for item in openngc_objects.parse_openngc(NGC_TEXT)}
    assert set(objects) == {"M 31", "NGC 7331", "NAME Stephan's Quintet", "NGC 5194", "IC 1613"}
    andromeda = objects["M 31"]
    assert andromeda.object_type == "G" and andromeda.common_names == ("Andromeda Galaxy",)
    assert abs(andromeda.ra_deg - 10.6847917) < 1e-6 and abs(andromeda.dec_deg - 41.2690556) < 1e-6
    assert (andromeda.major_axis_arcmin, andromeda.minor_axis_arcmin, andromeda.position_angle_deg) == (
        177.83,
        69.66,
        35.0,
    )
    assert andromeda.magnitude == pytest.approx(3.44) and andromeda.size_band == "B"
    assert objects["NGC 7331"].size_band == "IR" and objects["NGC 7331"].minor_axis_arcmin is None
    assert objects["NGC 7331"].magnitude == pytest.approx(10.35) and objects["IC 1613"].size_band is None
    assert objects["NAME Stephan's Quintet"].object_type == "GrG" and objects["NGC 5194"].object_type == "PaG"


def test_the_addendum_adds_objects_the_main_file_lacks(tmp_path: Path) -> None:
    """M 40 is a double star and is left out; M 45 comes from the addendum."""
    names = {item.main_id: item.object_type for item in openngc_objects.parse_openngc(ADDENDUM_TEXT)}
    assert names == {"M 45": "BNe"}
    _install(tmp_path)
    catalog = openngc_objects.get_openngc_catalog(tmp_path)
    assert catalog is not None
    assert {item.main_id for item in catalog.objects} >= {"M 45", "M 31"}


def test_cone_gives_nearest_first_and_a_missing_file_gives_none(tmp_path: Path) -> None:
    """A search lists objects by distance; with no file there is no catalog."""
    assert openngc_objects.get_openngc_catalog(tmp_path) is None
    _install(tmp_path)
    catalog = openngc_objects.get_openngc_catalog(tmp_path)
    assert catalog is not None
    found = catalog.cone(10.7, 41.3, 0.5)
    assert [item.main_id for item in found] == ["M 31"] and found[0].separation_arcsec < 600
    assert catalog.cone(200.0, -60.0, 1.0) == []


def test_an_object_is_found_by_its_common_name(tmp_path: Path) -> None:
    """A common name finds the object, and its own name still does."""
    _install(tmp_path)
    catalog = openngc_objects.get_openngc_catalog(tmp_path)
    assert catalog is not None
    for name in ("andromeda galaxy", "M 31", "m31"):
        found = catalog.find(name)
        assert found is not None and found.main_id == "M 31"
    assert catalog.find("No Such Nebula") is None
