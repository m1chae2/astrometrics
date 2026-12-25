"""Purpose: Tests for the plain name of what a target is.

Description: Checks that every SIMBAD code the library groups has a name, and
that a nebula SIMBAD calls a star cluster or a star takes its name from
OpenNGC. The
OpenNGC file is a small one made for the test, so nothing is downloaded.
"""

from pathlib import Path

import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.local_catalogs import openngc_objects
from astrometricslib.models.target import Target
from astrometricslib.utilities.target_kind import _kind_name
from astrometricslib.utilities.target_object_category import (
    CLUSTER_CODES,
    GALAXY_CODES,
    NEBULA_CODES,
    STAR_CODES,
)

OPENNGC_ROWS = """Name;Type;RA;Dec;Const;MajAx;MinAx;PosAng;M
NGC7000;HII;20:59:17.14;+44:31:43.6;Cyg;120.00;30.00;;
NGC6611;Neb;18:18:48.17;-13:48:26.0;Se2;120.00;25.00;;016
IC1396;Cl+N;21:38:58.00;+57:29:20.0;Cep;;;;
NGC6888;HII;20:12:06.55;+38:21:17.8;Cyg;20.00;10.00;;
NGC0001;*;00:07:15.84;+27:42:29.1;Peg;;;;
NGC1893;OCl;05:22:45.00;+33:24:42.0;Aur;25.00;;;
"""


@pytest.fixture
def openngc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Put a small OpenNGC file in the catalogs folder."""
    (tmp_path / "openngc").mkdir()
    (tmp_path / "openngc" / "NGC.csv").write_text(OPENNGC_ROWS)
    monkeypatch.setattr(openngc_objects, "catalog_cache_directory", lambda: tmp_path)


def _kind(target_id: str, object_type: str | None) -> str | None:
    """Name the kind of a target with this id and SIMBAD type.

    Returns
    -------
    kind : `str` or `None`
        The kind.
    """
    return Target(id=target_id, catalog={"object_type": object_type}).kind


def test_every_grouped_code_has_a_name() -> None:
    """No code the library puts in a category is left without a name."""
    codes = CLUSTER_CODES | GALAXY_CODES | NEBULA_CODES | STAR_CODES
    assert sorted(code for code in codes if _kind_name(code) is None) == []


@pytest.mark.parametrize(
    ("code", "kind"),
    [
        ("PN", "Planetary nebula"),
        ("LP?", "Possible long-period variable star"),
        ("Gl?", "Possible globular cluster"),
        ("Q?", "Possible quasar"),
        ("C?*", "Possible star cluster"),
        ("", None),
        ("Pl", None),
        (None, None),
    ],
)
def test_a_code_gives_its_plain_name(code: str | None, kind: str | None) -> None:
    """A question mark marks a candidate; an unknown code has no name."""
    assert _kind("Something", code) == kind


def test_a_target_with_no_catalog_values_has_no_kind() -> None:
    """A planet or a target no catalog knows has none."""
    assert Target(id="Jupiter").kind is None


@pytest.mark.usefixtures("openngc")
@pytest.mark.parametrize(
    ("target_id", "code", "kind"),
    [
        ("NGC 7000", "Cl*", "Emission nebula"),
        ("M_16", "OpC", "Nebula"),
        ("IC 1396", "OpC", "Star cluster with nebula"),
        ("NGC 1893", "OpC", "Open cluster"),
        ("M 13", "GlC", "Globular cluster"),
        ("NGC 6888", "WR*", "Emission nebula"),
        ("NGC 6888", "WR?", "Emission nebula"),
        # OpenNGC lists a star, or nothing: SIMBAD's word stays.
        ("NGC 1", "V*", "Variable star"),
        ("Vega", "dS*", "Delta Scuti star"),
    ],
)
def test_openngc_names_a_nebula_simbad_calls_something_else(target_id: str, code: str, kind: str) -> None:
    """The category stays with SIMBAD, whatever the name says."""
    assert _kind(target_id, code) == kind
    category = Target(id=target_id, catalog={"object_type": code})._category
    assert category == ("star" if code in {"WR*", "WR?", "V*", "dS*"} else "cluster")


def test_without_the_openngc_file_simbads_name_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing file is not an error."""
    monkeypatch.setattr(openngc_objects, "catalog_cache_directory", lambda: tmp_path)
    assert _kind("NGC 7000", "Cl*") == "Star cluster"


@pytest.mark.parametrize(
    ("nebula_type", "kind"),
    [("HII", "Star cluster with nebula"), ("RfN", "Star cluster with nebula"), ("PN", "Open cluster")],
)
def test_a_cluster_with_a_nebula_inside_is_named_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, nebula_type: str, kind: str
) -> None:
    """Its center within half the cluster's size; a planetary nebula not."""
    (tmp_path / "openngc").mkdir()
    header = OPENNGC_ROWS.splitlines()[0]
    row = f"NGC1432;{nebula_type};03:45:49.60;+24:22:04.0;Tau;60.00;;;;"
    (tmp_path / "openngc" / "NGC.csv").write_text(f"{header}\n{row}\n")
    monkeypatch.setattr(openngc_objects, "catalog_cache_directory", lambda: tmp_path)

    def cluster(size_arcmin: float | None) -> Target:
        """Make M 45 with a size.

        Returns
        -------
        target : `Target`
            The target.
        """
        return Target(
            id="M 45",
            sky=SkyCoord(56.87, 24.11, unit="deg"),
            catalog={"object_type": "OpC", "major_axis": size_arcmin and size_arcmin * u.arcmin},
        )

    assert cluster(76.0).kind == kind
    assert cluster(76.0)._category == "cluster"
    assert cluster(10.0).kind == "Open cluster"
    assert cluster(None).kind == "Open cluster"
