"""Purpose: Tests for `TargetCatalog.create`.

Description: Checks where a new target's position comes from (the caller,
the offline catalogs, then SIMBAD), that a name nobody knows still makes a
target, and that a name in use is refused. Uses small catalog files, a fake
SIMBAD driver and a mock storage, so nothing touches the network or real
data.
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from astropy.coordinates import SkyCoord
from astropy.table import Table

from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib._internal.drivers.local_catalogs import iau_star_names, openngc_objects
from astrometricslib.api.targets import TargetCatalog
from astrometricslib.foundation.errors import ConflictError, InvalidArgumentError
from astrometricslib.models.target import Target
from astrometricslib.pipelines.shared import target_records
from astrometricslib.test.synthetic.fake_simbad import FakeSimbad
from astrometricslib.utilities.target_object_category import catalog_object_type

OPENNGC_ROWS = (
    "Name;Type;RA;Dec;Const;MajAx;MinAx;PosAng;B-Mag;V-Mag;M;NGC;IC;Identifiers;Common names;Sources\n"
    "NGC6720;PN;18:53:35.08;+33:01:45.0;Lyr;1.27;;;9.70;8.80;057;;;;Ring Nebula;Type:1|RA:2|Dec:2\n"
)
"""One OpenNGC row: M 57."""

IAU_ROWS = (
    "Vega              Vega              HR 7001      alf   α     Lyr A    18369+3846  0.03  V  91262 172167"
    " 279.234735  38.783689 2016-06-30 \n"
)
"""One row of the IAU star names."""


def _simbad_knowing(positions: dict[str, tuple[float, float]]) -> FakeSimbad:
    """Build a SIMBAD stand-in that knows a fixed set of names.

    Parameters
    ----------
    positions : `dict` [`str`, `tuple` [`float`, `float`]]
        Right ascension and declination in degrees for each known name.

    Returns
    -------
    simbad : `FakeSimbad`
        The stand-in. A known name gets a one-row table with ``ra`` and
        ``dec``; any other name gets `None`.
    """

    def answer(name: str) -> Table | None:
        """Give the row for a known name.

        Parameters
        ----------
        name : `str`
            The name asked for.

        Returns
        -------
        table : `astropy.table.Table` or `None`
            A one-row table, or `None` for an unknown name.
        """
        if name not in positions:
            return None
        ra_deg, dec_deg = positions[name]
        return Table({"ra": [ra_deg], "dec": [dec_deg]})

    return FakeSimbad(objects=answer)


def _catalog(
    monkeypatch: pytest.MonkeyPatch, simbad: FakeSimbad, targets: list[Target] | None = None
) -> TargetCatalog:
    """Build a catalog over a mock storage with the fake SIMBAD driver.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Used to skip the frame scan and the save.
    simbad : `FakeSimbad`
        The SIMBAD stand-in.
    targets : `list` [`Target`], optional
        Targets the library already holds.

    Returns
    -------
    catalog : `TargetCatalog`
        The catalog.
    """
    monkeypatch.setattr(target_records, "reindex_frames", lambda target: None)
    monkeypatch.setattr(target_records, "save_targets", lambda api: None)
    storage = MagicMock()
    storage.get.return_value = list(targets or [])
    return TargetCatalog(MagicMock(), storage, drivers=Drivers(simbad=simbad))


def test_an_unlisted_name_gets_the_position_simbad_gives(monkeypatch: pytest.MonkeyPatch) -> None:
    """A name no offline catalog holds is looked up in SIMBAD."""
    simbad = _simbad_knowing({"Kemble 1": (59.25, 63.0)})
    catalog = _catalog(monkeypatch, simbad)

    target = catalog.create("Kemble_1")

    assert target.id == "Kemble 1"
    assert (target.sky.ra.deg, target.sky.dec.deg) == (59.25, 63.0)
    assert catalog._targets == [target]


@pytest.mark.parametrize(("name", "ra_deg"), [("M 57", 283.396), ("vega", 279.235)])
def test_the_offline_catalogs_are_asked_first(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, ra_deg: float
) -> None:
    """A nebula and a named star get a position with no SIMBAD question."""
    (tmp_path / "openngc").mkdir()
    (tmp_path / "openngc" / "NGC.csv").write_text(OPENNGC_ROWS, encoding="utf-8")
    (tmp_path / "iau").mkdir()
    (tmp_path / "iau" / "IAU-CSN.txt").write_text(IAU_ROWS, encoding="utf-8")
    for module in (openngc_objects, iau_star_names):
        monkeypatch.setattr(module, "catalog_cache_directory", lambda: tmp_path)
    simbad = _simbad_knowing({})
    catalog = _catalog(monkeypatch, simbad)

    target = catalog.create(name)

    assert target.sky.ra.deg == pytest.approx(ra_deg, abs=0.001)
    assert catalog_object_type(target) is None  # astrometry asks SIMBAD for it, as before
    assert simbad.object_calls == []


def test_a_given_position_skips_the_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    """``sky`` is stored as it is, and nobody is asked."""
    simbad = _simbad_knowing({"Kemble 1": (59.25, 63.0)})
    catalog = _catalog(monkeypatch, simbad)

    place = SkyCoord(10.0, 20.0, unit="deg")
    assert catalog.create("Kemble 1", sky=place).sky.separation(place).arcsec == pytest.approx(0.0)
    assert simbad.object_calls == []


@pytest.mark.parametrize("name", ["Nobody Knows", "Jupiter"])
def test_a_name_with_no_position_still_makes_a_target(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """An unknown name and a planet give a target whose sky is `None`."""
    catalog = _catalog(monkeypatch, _simbad_knowing({"Jupiter": (10.0, 10.0)}))

    target = catalog.create(name)

    assert (target.id, target.sky) == (name, None)


def test_a_name_that_exists_is_a_conflict(monkeypatch: pytest.MonkeyPatch) -> None:
    """The stored target is not touched and nothing is looked up."""
    simbad = _simbad_knowing({})
    catalog = _catalog(monkeypatch, simbad, [Target(id="M 57")])

    with pytest.raises(ConflictError, match="M 57"):
        catalog.create("m57")
    assert simbad.object_calls == []
    assert len(catalog._targets) == 1


def test_an_empty_name_or_a_wrong_position_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both raise before anything is made."""
    catalog = _catalog(monkeypatch, _simbad_knowing({}))

    with pytest.raises(InvalidArgumentError):
        catalog.create("  ")
    with pytest.raises(InvalidArgumentError):
        catalog.create("M 57", sky=(10.0, 20.0))  # type: ignore[arg-type]
    assert catalog._targets == []
