"""Purpose: Tests for naming a star from the Skiff and IAU files on the disk.

Description: `look_up_local_star` joins the Skiff and IAU answers for a
position, and `apply_local_answer` puts them on a star: the display name (an
IAU proper name, then a Bayer name, then the HD number), the id (Gaia id kept,
else ``HD <number>``, else the id it had), the V magnitude and the comparison
spectral type, with the catalogs named as the source. The fixture files are a
few rows in a temporary folder; no test touches the network.
"""

from pathlib import Path

import astropy.units as u
import pytest
from astropy.coordinates import SkyCoord

from astrometricslib._internal.drivers.local_catalogs import iau_star_names, skiff_types
from astrometricslib._internal.drivers.local_catalogs.test.test_local_catalog_readers import (
    GAMMA_CAS_DEC,
    GAMMA_CAS_DEC_DEG,
    GAMMA_CAS_RA,
    GAMMA_CAS_RA_DEG,
    IAU_TEXT,
    SKIFF_ROWS,
    skiff_line,
    write_skiff,
)
from astrometricslib.models.catalog_values import CatalogValues
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.shared.local_star_names import (
    apply_local_answer,
    local_catalogs_are_present,
    local_stars_in_circle,
    look_up_local_star,
)

VEGA_RA_DEG, VEGA_DEC_DEG = 279.234735, 38.783689


@pytest.fixture(autouse=True)
def fresh_readers() -> None:
    """Forget every loaded catalog so a test starts from its own files."""
    skiff_types._loaded.clear()
    iau_star_names._loaded.clear()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """Write gam Cas (Skiff only) and Vega (Skiff and the IAU list).

    Returns
    -------
    folder : `pathlib.Path`
        The catalogs folder.
    """
    write_skiff(
        tmp_path,
        [
            *SKIFF_ROWS[:3],
            skiff_line("1978rmsa.book.....M", "alf Lyr", "18 36 56.34", "+38 47 01.3", "A0Va", " 0.0"),
            skiff_line("1978rmsa.book.....M", "Vega", "18 36 56.34", "+38 47 01.3", "A0Va", " 0.0"),
            skiff_line("1978rmsa.book.....M", "HD 172167", "18 36 56.34", "+38 47 01.3", "A0Va", " 0.0"),
        ],
    )
    iau_path = tmp_path / iau_star_names.IAU_RELATIVE_PATH
    iau_path.parent.mkdir(parents=True)
    iau_path.write_text(IAU_TEXT, encoding="utf-8")
    return tmp_path


def _field_star(name: str = "FIELD_J14.1772+60.7167", **fields: object) -> StellarObject:
    """Build a star a run could only name by position.

    Parameters
    ----------
    name : `str`, optional
        The id and name.
    **fields : `object`
        More fields of the star.

    Returns
    -------
    star : `StellarObject`
        The star.
    """
    sky = SkyCoord(GAMMA_CAS_RA_DEG * u.deg, GAMMA_CAS_DEC_DEG * u.deg)
    return StellarObject(id=name, name=name, sky=sky, **fields)


def test_gamma_cas_is_named_by_its_bayer_name_and_hd_number(folder: Path) -> None:
    """Skiff gives gam Cas the Bayer name, HD id, V magnitude and type."""
    answer = look_up_local_star(GAMMA_CAS_RA_DEG, GAMMA_CAS_DEC_DEG, 10.0, folder)

    assert answer is not None
    assert answer.hd_id == "HD 5394"
    assert "* gam Cas" in answer.identifiers
    assert answer.spectral_type == "B0IV"
    assert (answer.magnitude, answer.magnitude_band) == (2.4, "V")
    assert answer.sources == ("Skiff B/mk",)

    star = _field_star()
    apply_local_answer(star, answer)
    assert star.id == "HD 5394"
    assert star.name == "* gam Cas"
    assert star.catalog.source == "Skiff B/mk"
    assert star.catalog.spectral_type == "B0IV"
    assert star.catalog.mag == pytest.approx(2.4)
    assert "HD 5394" not in star.catalog.aliases


def test_an_iau_proper_name_beats_the_bayer_name(folder: Path) -> None:
    """Vega is called Vega, with the IAU magnitude and the Skiff type."""
    answer = look_up_local_star(VEGA_RA_DEG, VEGA_DEC_DEG, 10.0, folder)
    star = _field_star()
    apply_local_answer(star, answer)

    assert star.name == "Vega"
    assert star.id == "HD 172167"
    assert star.catalog.source == "IAU WGSN + Skiff B/mk"
    assert star.catalog.mag == pytest.approx(0.03)
    assert "* alf Lyr" in star.catalog.aliases


def test_a_gaia_id_is_kept_and_so_is_the_g_magnitude(folder: Path) -> None:
    """A Gaia star keeps its id and G magnitude; the name is local."""
    answer = look_up_local_star(VEGA_RA_DEG, VEGA_DEC_DEG, 10.0, folder)
    sky = SkyCoord(VEGA_RA_DEG * u.deg, VEGA_DEC_DEG * u.deg)
    star = StellarObject(
        id="Gaia DR3 77",
        name="Gaia DR3 77",
        sky=sky,
        catalog=CatalogValues(source="Gaia DR3", job_id="", sky=sky, mag=0.4, band="G"),
    )

    apply_local_answer(star, answer)

    assert star.id == "Gaia DR3 77"
    assert star.name == "Vega"
    assert (star.catalog.mag, star.catalog.band) == (0.4, "G")
    assert star.catalog.source == "Gaia DR3 + IAU WGSN + Skiff B/mk"
    assert star.catalog.spectral_type == "A0Va"


def test_simbad_values_are_replaced_by_the_local_ones(folder: Path) -> None:
    """A SIMBAD star takes Skiff's type and the IAU magnitude."""
    answer = look_up_local_star(VEGA_RA_DEG, VEGA_DEC_DEG, 10.0, folder)
    sky = SkyCoord(VEGA_RA_DEG * u.deg, VEGA_DEC_DEG * u.deg)
    star = StellarObject(
        id="* alf Lyr",
        name="* alf Lyr",
        sky=sky,
        catalog=CatalogValues(
            source="SIMBAD",
            job_id="",
            sky=sky,
            spectral_type="K3II",
            mag=3.1,
            band="V",
            aliases=["HD 172167"],
        ),
    )

    apply_local_answer(star, answer)

    assert star.id == "HD 172167"
    assert (star.catalog.spectral_type, star.catalog.mag) == ("A0Va", pytest.approx(0.03))
    assert star.catalog.source == "SIMBAD + IAU WGSN + Skiff B/mk"


def test_no_star_near_the_position_gives_none(folder: Path) -> None:
    """A position with no catalog star answers nothing."""
    assert look_up_local_star(100.0, -50.0, 20.0, folder) is None


def test_a_missing_folder_answers_nothing(tmp_path: Path) -> None:
    """With no file on the disk the lookup is a status, not an error."""
    assert look_up_local_star(GAMMA_CAS_RA_DEG, GAMMA_CAS_DEC_DEG, 20.0, tmp_path) is None
    assert local_catalogs_are_present(tmp_path) is False
    assert local_stars_in_circle(GAMMA_CAS_RA_DEG, GAMMA_CAS_DEC_DEG, 1.0, tmp_path) == []


def test_a_circle_lists_each_star_once_with_its_iau_name(folder: Path) -> None:
    """Vega's Skiff and IAU entries join; other IAU entries stand alone."""
    answers = local_stars_in_circle(150.0, 40.0, 180.0, folder)
    names = sorted(answer.identifiers[0] for answer in answers)

    assert len(answers) == 4
    assert "Absolutno" in names
    assert sum("Vega" in answer.identifiers for answer in answers) == 1
    assert local_catalogs_are_present(folder) is True
    assert GAMMA_CAS_RA == "0 56 42.53" and GAMMA_CAS_DEC == "+60 43 00.3"


ALBIREO_RA_DEG, ALBIREO_DEC_DEG = 292.680333, 27.959667


@pytest.fixture
def albireo_folder(tmp_path: Path) -> Path:
    """Write Albireo's two Skiff entries, 0.4 arcseconds apart.

    Returns
    -------
    folder : `pathlib.Path`
        The catalogs folder; HD 183912 (A, V 3.1, K3II) is slightly farther
        from the test position than HD 183913 (B, V 5.2, B9.5V).
    """
    write_skiff(
        tmp_path,
        [
            skiff_line("1943MKAtl.C......0M", "HD 183912", "19 30 43.25", "+27 57 34.8", "K3II", " 3.1"),
            skiff_line("1943MKAtl.C......0M", "HD 183913", "19 30 43.28", "+27 57 34.8", "B9.5V", " 5.2"),
        ],
    )
    return tmp_path


def test_the_brightest_of_two_unresolved_stars_names_the_detection(albireo_folder: Path) -> None:
    """A detection nearer the faint companion takes the bright star's name."""
    answer = look_up_local_star(ALBIREO_RA_DEG + 0.00001, ALBIREO_DEC_DEG, 10.0, albireo_folder)

    assert answer is not None
    assert answer.hd_id == "HD 183912"
    assert answer.spectral_type == "K3II"
    assert answer.magnitude == pytest.approx(3.1)


def test_a_resolved_neighbor_does_not_win_by_brightness(tmp_path: Path) -> None:
    """A bright star several arcseconds away does not name the detection."""
    write_skiff(
        tmp_path,
        [
            skiff_line("1943MKAtl.C......0M", "HD 1", "19 30 43.25", "+27 57 34.8", "K3II", " 3.1"),
            skiff_line("1943MKAtl.C......0M", "HD 2", "19 30 43.25", "+27 57 59.8", "B9.5V", " 5.2"),
        ],
    )

    answer = look_up_local_star(292.680208, 27.959667, 40.0, tmp_path)

    assert answer is not None
    assert answer.hd_id == "HD 1"
