"""Purpose: Tests that the astrometry naming asks the local catalogs first.

Description: The Skiff and IAU files on the disk name a star (an IAU proper
name, then a Bayer name, then the HD number), give its V magnitude and its
comparison spectral type, and let a run leave SIMBAD unasked. Each test writes
a few rows of those files into a temporary folder and runs
`StarIdentifier.identify_stars_with_wcs` with a fake plate solution; nothing
touches the network or the real catalogs folder.
"""

from pathlib import Path
from unittest.mock import MagicMock

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord
from astropy.table import Column, MaskedColumn, Table

from astrometricslib._internal.drivers.local_catalogs import iau_star_names, skiff_types
from astrometricslib._internal.drivers.local_catalogs.test.test_local_catalog_readers import (
    IAU_TEXT,
    skiff_line,
    write_skiff,
)
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.astrometry.test.gaia_field_fakes import use_field_stars
from astrometricslib.pipelines.astrometry.test.processing.test_star_identifier import (
    VEGA_DEC_DEG,
    VEGA_RA_DEG,
    _make_star_identifier,
    _stars_at,
)


@pytest.fixture(autouse=True)
def fresh_readers() -> None:
    """Forget every loaded catalog so a test starts from its own files."""
    skiff_types._loaded.clear()
    iau_star_names._loaded.clear()


def write_vega_catalogs(folder: Path, skiff_type: str = "A0Va") -> None:
    """Write Vega into a Skiff file and an IAU list under a catalogs folder.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    skiff_type : `str`, optional
        The type the Skiff row gives Vega.
    """
    write_skiff(
        folder,
        [
            skiff_line(
                "1978rmsa.book.....M",
                "alf Lyr",
                "18 36 56.34",
                "+38 47 01.3",
                skiff_type,
                " 0.0",
                standard="+",
            ),
            skiff_line("1978rmsa.book.....M", "Vega", "18 36 56.34", "+38 47 01.3", skiff_type, " 0.0"),
            skiff_line("1978rmsa.book.....M", "HD 172167", "18 36 56.34", "+38 47 01.3", skiff_type, " 0.0"),
        ],
    )
    iau_path = folder / iau_star_names.IAU_RELATIVE_PATH
    iau_path.parent.mkdir(parents=True, exist_ok=True)
    iau_path.write_text(IAU_TEXT, encoding="utf-8")


def fake_wcs_for(positions: list[SkyCoord]) -> MagicMock:
    """Make a fake plate solution that maps pixel ``x`` to ``positions[x]``.

    Parameters
    ----------
    positions : `list` [`SkyCoord`]
        The sky position of each star, by its pixel x.

    Returns
    -------
    wcs : `unittest.mock.MagicMock`
        The stand-in for a solved sky map.
    """
    fake_wcs = MagicMock()
    fake_wcs.wcs.crval = [VEGA_RA_DEG, VEGA_DEC_DEG]
    fake_wcs.all_pix2world.side_effect = lambda x, _y, _origin: (
        float(positions[int(x)].ra.deg),
        float(positions[int(x)].dec.deg),
    )
    return fake_wcs


def vega_position() -> SkyCoord:
    """Give Vega's catalog position.

    Returns
    -------
    position : `SkyCoord`
        The J2000 position the fixture catalogs list.
    """
    return SkyCoord(VEGA_RA_DEG * u.deg, VEGA_DEC_DEG * u.deg)


def simbad_vega_table(spectral_type: str = "K3II", magnitude: float = 3.1) -> Table:
    """Build a one-row SIMBAD answer for Vega.

    Parameters
    ----------
    spectral_type : `str`, optional
        The type SIMBAD gives.
    magnitude : `float`, optional
        The V magnitude SIMBAD gives.

    Returns
    -------
    table : `astropy.table.Table`
        The answer.
    """
    return Table({
        "main_id": Column(["* alf Lyr"], dtype=object),
        "ids": Column(["NAME Vega|* alf Lyr|HD 172167"], dtype=object),
        "sp_type": MaskedColumn([spectral_type], mask=[False], dtype=object),
        "otype": Column(["*"], dtype=object),
        "V": MaskedColumn([magnitude], mask=[False]),
        "ra": [VEGA_RA_DEG],
        "dec": [VEGA_DEC_DEG],
    })


def test_a_star_is_named_from_the_local_catalogs_when_simbad_is_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Vega gets its proper name, HD id, magnitude and type, not FIELD_J."""
    write_vega_catalogs(tmp_path)
    use_field_stars(monkeypatch, table=None)
    identifier = _make_star_identifier()
    identifier.local_catalog_folder = str(tmp_path)
    monkeypatch.setattr(
        identifier.simbad, "query_region", MagicMock(side_effect=ExternalServiceError("down"))
    )
    stars = _stars_at(identifier, [(0.0, 0.0)])

    identifier.identify_stars_with_wcs(stars, fake_wcs_for([vega_position()]), width=1000, height=1000)

    star = stars[0]
    assert star.id == "HD 172167"
    assert star.name == "Vega"
    assert star.catalog.mag == pytest.approx(0.03)
    assert star.catalog.band == "V"
    assert star.catalog.spectral_type == "A0Va"
    assert star.catalog.source == "IAU WGSN + Skiff B/mk"
    assert "* alf Lyr" in star.catalog.aliases
    assert identifier.local_answer_count == 1


def test_local_values_win_over_simbad_for_name_magnitude_and_type(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SIMBAD still names the match; Skiff's type and the IAU magnitude win."""
    write_vega_catalogs(tmp_path, skiff_type="A0Va")
    use_field_stars(monkeypatch, table=None)
    identifier = _make_star_identifier()
    identifier.local_catalog_folder = str(tmp_path)
    monkeypatch.setattr(identifier.simbad, "query_region", MagicMock(return_value=simbad_vega_table()))
    stars = _stars_at(identifier, [(0.0, 0.0)])

    identifier.identify_stars_with_wcs(stars, fake_wcs_for([vega_position()]), width=1000, height=1000)

    star = stars[0]
    assert star.catalog.spectral_type == "A0Va"
    assert star.catalog.mag == pytest.approx(0.03)
    assert star.name == "Vega"
    assert star.id == "HD 172167"
    assert star.catalog.source.startswith("SIMBAD")
    assert "Skiff B/mk" in star.catalog.source


def test_simbad_is_left_unasked_when_the_local_catalogs_answer_every_star(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A star target with every star answered locally sends no SIMBAD call."""
    write_vega_catalogs(tmp_path)
    use_field_stars(monkeypatch, table=None)
    identifier = _make_star_identifier()
    identifier.local_catalog_folder = str(tmp_path)
    identifier.target_may_need_object_types = False
    query = MagicMock(return_value=simbad_vega_table())
    monkeypatch.setattr(identifier.simbad, "query_region", query)
    stars = _stars_at(identifier, [(0.0, 0.0)])

    identifier.identify_stars_with_wcs(stars, fake_wcs_for([vega_position()]), width=1000, height=1000)

    query.assert_not_called()
    assert identifier.simbad_skipped_for_local_answers is True
    assert stars[0].name == "Vega"


def test_simbad_is_asked_when_the_target_may_be_an_extended_object(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default (target type unknown) keeps the SIMBAD request."""
    write_vega_catalogs(tmp_path)
    use_field_stars(monkeypatch, table=None)
    identifier = _make_star_identifier()
    identifier.local_catalog_folder = str(tmp_path)
    query = MagicMock(return_value=simbad_vega_table())
    monkeypatch.setattr(identifier.simbad, "query_region", query)
    stars = _stars_at(identifier, [(0.0, 0.0)])

    identifier.identify_stars_with_wcs(stars, fake_wcs_for([vega_position()]), width=1000, height=1000)

    query.assert_called_once()
    assert identifier.simbad_skipped_for_local_answers is False


def test_simbad_is_asked_when_a_star_has_neither_a_local_nor_a_gaia_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second star that no catalog on the disk names brings SIMBAD back."""
    write_vega_catalogs(tmp_path)
    use_field_stars(monkeypatch, table=None)
    identifier = _make_star_identifier()
    identifier.local_catalog_folder = str(tmp_path)
    identifier.target_may_need_object_types = False
    query = MagicMock(return_value=simbad_vega_table())
    monkeypatch.setattr(identifier.simbad, "query_region", query)
    stars = _stars_at(identifier, [(0.0, 0.0), (1.0, 0.0)])
    other = SkyCoord(VEGA_RA_DEG * u.deg, (VEGA_DEC_DEG + 0.05) * u.deg)

    identifier.identify_stars_with_wcs(stars, fake_wcs_for([vega_position(), other]), width=1000, height=1000)

    query.assert_called_once()
    assert stars[0].name == "Vega"
    assert stars[1].id.startswith("FIELD_J")


def test_simbad_is_left_unasked_when_gaia_names_the_other_stars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Local answers and Gaia matches for the rest leave SIMBAD unasked."""
    write_vega_catalogs(tmp_path)
    other = SkyCoord(VEGA_RA_DEG * u.deg, (VEGA_DEC_DEG + 0.05) * u.deg)
    gaia_table = Table({
        "source_id": ["11"],
        "ra": [float(other.ra.deg)],
        "dec": [float(other.dec.deg)],
        "phot_g_mean_mag": [12.0],
        "DESIGNATION": ["Gaia DR3 11"],
        "pmra": [0.0],
        "pmdec": [0.0],
    })
    use_field_stars(monkeypatch, gaia_table, SkyCoord([other.ra], [other.dec]))
    identifier = _make_star_identifier()
    identifier.local_catalog_folder = str(tmp_path)
    identifier.target_may_need_object_types = False
    query = MagicMock(return_value=simbad_vega_table())
    monkeypatch.setattr(identifier.simbad, "query_region", query)
    stars = _stars_at(identifier, [(0.0, 0.0), (1.0, 0.0)])

    identifier.identify_stars_with_wcs(stars, fake_wcs_for([vega_position(), other]), width=1000, height=1000)

    query.assert_not_called()
    assert stars[0].id == "HD 172167"
    assert stars[1].id == "Gaia DR3 11"


def test_a_faint_gaia_neighbor_does_not_give_a_bright_star_its_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A G 14 Gaia star near Vega (V 0.03) is not Vega: the HD id is kept."""
    write_vega_catalogs(tmp_path)
    neighbor = vega_position().directional_offset_by(0 * u.deg, 4.0 * u.arcsec)
    gaia_table = Table({
        "source_id": ["99"],
        "ra": [float(neighbor.ra.deg)],
        "dec": [float(neighbor.dec.deg)],
        "phot_g_mean_mag": [14.0],
        "DESIGNATION": ["Gaia DR3 99"],
        "pmra": [0.0],
        "pmdec": [0.0],
    })
    use_field_stars(monkeypatch, gaia_table, SkyCoord([neighbor.ra], [neighbor.dec]))
    identifier = _make_star_identifier()
    identifier.local_catalog_folder = str(tmp_path)
    identifier.target_may_need_object_types = False
    monkeypatch.setattr(identifier.simbad, "query_region", MagicMock(return_value=simbad_vega_table()))
    stars = _stars_at(identifier, [(0.0, 0.0)])

    identifier.identify_stars_with_wcs(stars, fake_wcs_for([vega_position()]), width=1000, height=1000)

    assert stars[0].id == "HD 172167"
    assert stars[0].catalog.mag == pytest.approx(0.03)


def test_a_star_gaia_matches_keeps_its_gaia_id_and_g_magnitude(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Gaia match of like brightness keeps its id and G; name is local."""
    write_vega_catalogs(tmp_path)
    gaia_table = Table({
        "source_id": ["77"],
        "ra": [VEGA_RA_DEG],
        "dec": [VEGA_DEC_DEG],
        "phot_g_mean_mag": [0.5],
        "DESIGNATION": ["Gaia DR3 77"],
        "pmra": [0.0],
        "pmdec": [0.0],
    })
    use_field_stars(monkeypatch, gaia_table, SkyCoord([VEGA_RA_DEG] * u.deg, [VEGA_DEC_DEG] * u.deg))
    identifier = _make_star_identifier()
    identifier.local_catalog_folder = str(tmp_path)
    identifier.target_may_need_object_types = False
    monkeypatch.setattr(identifier.simbad, "query_region", MagicMock(return_value=simbad_vega_table()))
    stars = _stars_at(identifier, [(0.0, 0.0)])

    identifier.identify_stars_with_wcs(stars, fake_wcs_for([vega_position()]), width=1000, height=1000)

    star: StellarObject = stars[0]
    assert star.id == "Gaia DR3 77"
    assert star.name == "Vega"
    assert star.catalog.band == "G"
    assert star.catalog.mag == pytest.approx(0.5)
    assert star.catalog.spectral_type == "A0Va"
    assert "HD 172167" in star.catalog.aliases
    assert "Skiff B/mk" in star.catalog.source


def test_without_local_catalogs_the_naming_is_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty catalogs folder leaves SIMBAD asked and its values in place."""
    use_field_stars(monkeypatch, table=None)
    identifier = _make_star_identifier()
    identifier.local_catalog_folder = str(tmp_path)
    identifier.target_may_need_object_types = False
    query = MagicMock(return_value=simbad_vega_table())
    monkeypatch.setattr(identifier.simbad, "query_region", query)
    stars = _stars_at(identifier, [(0.0, 0.0)])

    identifier.identify_stars_with_wcs(stars, fake_wcs_for([vega_position()]), width=1000, height=1000)

    query.assert_called_once()
    assert stars[0].catalog.source == "SIMBAD"
    assert stars[0].catalog.spectral_type == "K3II"
    assert identifier.local_answer_count == 0
