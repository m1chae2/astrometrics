"""Tests for the Hipparcos and Bright Star Catalogue readers.

The fixture files are a few rows written into a temporary folder in the real
byte layouts of the VizieR ``ReadMe`` pages (I/239 and V/50). No test touches
the network or the real catalogs folder.
"""

import gzip
from pathlib import Path

import pytest

from astrometricslib._internal.drivers.local_catalogs import bright_star_names, column_cache, hipparcos_stars

# gam Cas as the two catalogs give it.
GAMMA_CAS_HIP_RA, GAMMA_CAS_HIP_DEC = 14.17720640, 60.71674230
FAST_STAR_RA, FAST_STAR_DEC = 150.0, 20.0
FAST_STAR_PM_DEC_MAS = 1000.0


def place(width: int, fields: dict[int, str]) -> str:
    """Write a fixed-width row from text placed at byte offsets.

    Parameters
    ----------
    width : `int`
        The row length.
    fields : `dict` [`int`, `str`]
        The text to put at each 0-based start byte.

    Returns
    -------
    line : `str`
        The row, padded with spaces.
    """
    characters = [" "] * width
    for start, text in fields.items():
        characters[start : start + len(text)] = text
    return "".join(characters)


def hipparcos_line(
    hip: int,
    ra: float,
    dec: float,
    pm_ra: float,
    pm_dec: float,
    vmag: str = " 2.39",
    hd: str = "",
    bd: str = "",
    spectral_type: str = "",
) -> str:
    """Write one row of ``hip_main.dat`` in the catalog's byte layout.

    Parameters
    ----------
    hip : `int`
        The Hipparcos number.
    ra, dec : `float`
        The position in degrees at epoch 1991.25.
    pm_ra, pm_dec : `float`
        The proper motion in milliarcseconds per year.
    vmag : `str`, optional
        The V magnitude text.
    hd : `str`, optional
        The HD number text.
    bd : `str`, optional
        The Bonner Durchmusterung field.
    spectral_type : `str`, optional
        The spectral type.

    Returns
    -------
    line : `str`
        The 450-byte row.
    """
    return place(
        450,
        {
            0: "H",
            8: f"{hip:>6}",
            41: vmag,
            51: f"{ra:12.8f}",
            64: f"{dec:12.8f}",
            87: f"{pm_ra:8.2f}",
            96: f"{pm_dec:8.2f}",
            245: " 0.034",
            390: f"{hd:>6}",
            397: bd,
            435: spectral_type,
        },
    )


def bright_star_line(
    hr: int,
    name: str,
    hd: str,
    ra: str,
    dec: str,
    vmag: str = " 2.47",
    pm_ra: str = " 0.026",
    pm_dec: str = "-0.003",
) -> str:
    """Write one row of the Bright Star Catalogue ``catalog`` file.

    Parameters
    ----------
    hr : `int`
        The Harvard Revised number.
    name : `str`
        The 10-character name field.
    hd : `str`
        The HD number text (6 characters, may be blank).
    ra : `str`
        Right ascension for J2000 as ``hhmmss.s`` (8 characters).
    dec : `str`
        Declination for J2000 as ``sddmmss`` (7 characters).
    vmag : `str`, optional
        The V magnitude text.
    pm_ra, pm_dec : `str`, optional
        The proper motions in arcseconds per year.

    Returns
    -------
    line : `str`
        The 197-byte row.
    """
    return place(
        197,
        {
            0: f"{hr:>4}",
            4: name,
            25: hd,
            75: ra,
            83: dec,
            102: vmag,
            127: "B0IVe",
            148: pm_ra,
            154: pm_dec,
        },
    )


def write_hipparcos(folder: Path, lines: list[str]) -> Path:
    """Write a Hipparcos file into a catalogs folder.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    lines : `list` [`str`]
        The rows.

    Returns
    -------
    path : `pathlib.Path`
        The file.
    """
    path = folder / hipparcos_stars.HIPPARCOS_RELATIVE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_bright_stars(folder: Path, lines: list[str]) -> Path:
    """Write a gzip Bright Star Catalogue file into a catalogs folder.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    lines : `list` [`str`]
        The rows.

    Returns
    -------
    path : `pathlib.Path`
        The file.
    """
    path = folder / bright_star_names.BRIGHT_STAR_RELATIVE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="latin-1") as stream:
        stream.write("\n".join(lines) + "\n")
    return path


HIPPARCOS_ROWS = [
    hipparcos_line(
        4427,
        GAMMA_CAS_HIP_RA,
        GAMMA_CAS_HIP_DEC,
        25.65,
        -3.82,
        hd="5394",
        bd="+60  143",
        spectral_type="B0IVe",
    ),
    hipparcos_line(99999, FAST_STAR_RA, FAST_STAR_DEC, 0.0, FAST_STAR_PM_DEC_MAS, vmag=" 8.10"),
]
BRIGHT_STAR_ROWS = [
    bright_star_line(264, "   Gam Cas", "  5394", "005642.5", "+604300"),
    bright_star_line(15, " 21Alp And", "   358", "000823.3", "+290522"),
    bright_star_line(7001, "  3    Lyr", "172167", "183656.3", "+384701"),
    bright_star_line(1, "   Alp1Cap", "100000", "200715.0", "-124701"),
]


@pytest.fixture(autouse=True)
def fresh_readers() -> None:
    """Forget every loaded catalog so a test starts from the files."""
    hipparcos_stars._loaded.clear()
    bright_star_names._loaded.clear()


def test_hipparcos_row_is_parsed_with_its_cross_identifications(tmp_path: Path) -> None:
    """HIP, V, proper motion, B-V, HD, BD and type come out of their bytes."""
    write_hipparcos(tmp_path, HIPPARCOS_ROWS)
    catalog = hipparcos_stars.get_hipparcos_catalog(tmp_path)
    star = catalog.cone(GAMMA_CAS_HIP_RA, GAMMA_CAS_HIP_DEC, 5.0, epoch=hipparcos_stars.HIPPARCOS_EPOCH)[0]

    assert star.hip == 4427
    assert star.hd == 5394
    assert star.magnitude == pytest.approx(2.39)
    assert star.color_bv == pytest.approx(0.034)
    assert (star.pm_ra_mas_per_year, star.pm_dec_mas_per_year) == pytest.approx((25.65, -3.82))
    assert star.durchmusterung_names == ("BD+60 143",)
    assert star.spectral_type == "B0IVe"
    assert star.separation_arcsec < 0.01
    assert catalog.star_count == 2


def test_hipparcos_cache_is_written_and_reused(tmp_path: Path) -> None:
    """A second process opens the saved cache and gets the same star."""
    path = write_hipparcos(tmp_path, HIPPARCOS_ROWS)
    hipparcos_stars.get_hipparcos_catalog(tmp_path)
    assert column_cache.cache_folder(path).is_dir()
    hipparcos_stars._loaded.clear()
    again = hipparcos_stars.get_hipparcos_catalog(tmp_path)
    assert again.cone(GAMMA_CAS_HIP_RA, GAMMA_CAS_HIP_DEC, 5.0, 1991.25)[0].hd == 5394


def test_hipparcos_cone_moves_a_fast_star_by_its_proper_motion(tmp_path: Path) -> None:
    """A star moving 1 arcsec a year is 8.75 arcsec north at J2000."""
    write_hipparcos(tmp_path, HIPPARCOS_ROWS)
    catalog = hipparcos_stars.get_hipparcos_catalog(tmp_path)
    moved_dec = FAST_STAR_DEC + 8.75 * FAST_STAR_PM_DEC_MAS / 3.6e6

    assert catalog.cone(FAST_STAR_RA, moved_dec, 3.0, epoch=2000.0)[0].hip == 99999
    assert catalog.cone(FAST_STAR_RA, moved_dec, 3.0, epoch=hipparcos_stars.HIPPARCOS_EPOCH) == []
    assert catalog.cone(FAST_STAR_RA, FAST_STAR_DEC, 3.0, epoch=2000.0) == []
    found = catalog.cone(FAST_STAR_RA, moved_dec, 3.0, epoch=2000.0)[0]
    assert found.dec_deg == pytest.approx(moved_dec)
    assert found.epoch == pytest.approx(2000.0)


def test_missing_hipparcos_and_bright_star_files_give_none(tmp_path: Path) -> None:
    """A missing file is a status: the readers return None."""
    assert hipparcos_stars.get_hipparcos_catalog(tmp_path) is None
    assert bright_star_names.get_bright_star_catalog(tmp_path) is None


def test_bright_star_names_follow_simbad_style(tmp_path: Path) -> None:
    """Bayer and Flamsteed names are written ``* gam Cas`` and ``* 21 And``."""
    write_bright_stars(tmp_path, BRIGHT_STAR_ROWS)
    catalog = bright_star_names.get_bright_star_catalog(tmp_path)
    by_hr = {star.hr: star for star in catalog.stars}

    assert by_hr[264].names == ("* gam Cas",)
    assert by_hr[15].names == ("* alf And", "* 21 And")
    assert by_hr[7001].names == ("* 3 Lyr",)
    assert by_hr[1].names == ("* alf01 Cap",)
    assert by_hr[264].hd == 5394
    assert by_hr[264].magnitude == pytest.approx(2.47)
    assert by_hr[264].pm_ra_mas_per_year == pytest.approx(26.0)
    assert by_hr[1].dec_deg < 0
    assert by_hr[264].ra_deg == pytest.approx((56 / 60 + 42.5 / 3600) * 15.0)


def test_bright_star_cone_finds_the_star_and_propagates(tmp_path: Path) -> None:
    """A cone search returns the star near its J2000 position."""
    write_bright_stars(tmp_path, BRIGHT_STAR_ROWS)
    catalog = bright_star_names.get_bright_star_catalog(tmp_path)
    star = catalog.cone(14.177, 60.7167, 10.0)[0]

    assert star.hr == 264
    later = catalog.cone(14.177, 60.7167, 10.0, epoch=2050.0)
    assert later[0].ra_deg > star.ra_deg


@pytest.mark.parametrize(
    ("name", "hr"),
    [
        ("Alpha Andromedae", 15),
        ("alp And", 15),
        ("21 And", 15),
        ("* alf And", 15),
        ("HD 358", 15),
        ("hr 15", 15),
        ("Gamma Cassiopeiae", 264),
        ("alpha1 Capricorni", 1),
        ("Alpha 1 Cap", 1),
        ("Alpha Capricorni", 1),
    ],
)
def test_a_bright_star_is_found_by_each_of_its_names(tmp_path: Path, name: str, hr: int) -> None:
    """A name may be written out, shortened or a catalog number."""
    write_bright_stars(tmp_path, BRIGHT_STAR_ROWS)
    catalog = bright_star_names.get_bright_star_catalog(tmp_path)
    assert catalog is not None
    found = catalog.find(name)
    assert found is not None and found.hr == hr
    assert catalog.find("Alpha Nowhere") is None
