"""Tests for the Skiff, IAU and VSX readers, the sky index and the cache.

The fixture files are a handful of rows written into a temporary folder in
the real layouts. No test touches the network or the real catalogs folder.
"""

import os
from pathlib import Path

import numpy as np
import pytest

from astrometricslib._internal.drivers.local_catalogs import (
    column_cache,
    iau_star_names,
    skiff_types,
    vsx_variables,
)
from astrometricslib._internal.drivers.local_catalogs.sky_index import SkyIndex

GAMMA_CAS_RA = "0 56 42.53"
GAMMA_CAS_DEC = "+60 43 00.3"
GAMMA_CAS_RA_DEG = (56 / 60 + 42.53 / 3600) * 15.0
GAMMA_CAS_DEC_DEG = 60 + 43 / 60 + 0.3 / 3600


def skiff_line(
    bibcode: str,
    name: str,
    ra: str,
    dec: str,
    spectral_type: str,
    magnitude: str = " 2.4",
    band: str = "V",
    standard: str = " ",
) -> str:
    """Write one row of ``mktypes.dat`` in the catalog's byte layout.

    Parameters
    ----------
    bibcode : `str`
        The 19-character bibcode.
    name : `str`
        The star name.
    ra : `str`
        Right ascension as hours, minutes and seconds.
    dec : `str`
        Declination as sign, degrees, minutes and seconds.
    spectral_type : `str`
        The spectral type.
    magnitude : `str`, optional
        The magnitude text.
    band : `str`, optional
        The magnitude band.
    standard : `str`, optional
        ``+`` for an MK standard.

    Returns
    -------
    line : `str`
        The row.
    """
    position = f"{ra:>11} {dec:>11} T {magnitude:<5}{band:<2}{standard}"
    return f"{bibcode:<19}  {name:<27} {position}{spectral_type:<26} remark"


SKIFF_ROWS = [
    # gam Cas: a standard row (1943), a newer row with a class (1957) and a
    # newer row with no class (1977).
    skiff_line("1943MKAtl.C......0M", "gam Cas", GAMMA_CAS_RA, GAMMA_CAS_DEC, "B0IV", standard="+"),
    skiff_line("1957ApJ...125..622O", "gam Cas", GAMMA_CAS_RA, GAMMA_CAS_DEC, "B0.5IVep"),
    skiff_line("1977PW&SO...2...71S", "HD 5394", GAMMA_CAS_RA, GAMMA_CAS_DEC, "em"),
    # No standard: the newest row with a class beats a newer row without one.
    skiff_line(
        "1960AJ.....65..000A", "HD 100", " 1 00 00.00", "+10 00 00.0", "K1III", magnitude=" 6.1", band="R"
    ),
    skiff_line(
        "1960AJ.....65..001A", "HD 100", " 1 00 00.00", "+10 00 00.0", "K1III", magnitude=" 6.2", band="V"
    ),
    skiff_line("1990AJ.....99..000B", "BD+10 1", " 1 00 00.01", "+10 00 00.0", "K2"),
    # No row has a class: the newest wins; a star 2 arcsec away stays apart.
    skiff_line("1950ApJ...111..000C", "HD 200", " 2 00 00.00", "-20 00 00.0", "G5"),
    skiff_line("1980ApJ...222..000D", "HD 200", " 2 00 00.00", "-20 00 00.0", "G4"),
    skiff_line("1999ApJ...333..000E", "HD 201", " 2 00 00.13", "-20 00 02.0", "M0"),
]


def write_skiff(folder: Path, rows: list[str]) -> Path:
    """Write a Skiff file into a catalogs folder.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    rows : `list` [`str`]
        The rows.

    Returns
    -------
    path : `pathlib.Path`
        The file.
    """
    path = folder / skiff_types.SKIFF_RELATIVE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def fresh_readers() -> None:
    """Forget every loaded catalog so a test starts from the files."""
    skiff_types._loaded.clear()
    vsx_variables._loaded.clear()
    iau_star_names._loaded.clear()


def test_skiff_picks_the_newest_standard_row_for_gamma_cas(tmp_path: Path) -> None:
    """Three gam Cas rows give the newest standard type, all names and V."""
    write_skiff(tmp_path, SKIFF_ROWS)
    catalog = skiff_types.get_skiff_catalog(tmp_path)
    stars = catalog.cone(GAMMA_CAS_RA_DEG, GAMMA_CAS_DEC_DEG, 5.0)
    assert len(stars) == 1
    star = stars[0]
    assert star.spectral_type == "B0IV"
    assert star.is_mk_standard and star.has_luminosity_class
    assert star.spectral_type_year == 1943
    assert star.names == ("gam Cas", "HD 5394")
    assert star.magnitude == pytest.approx(2.4)
    assert star.magnitude_band == "V"
    assert star.row_count == 3
    assert star.separation_arcsec < 0.01


def test_skiff_without_a_standard_takes_the_newest_row_with_a_class(tmp_path: Path) -> None:
    """A newer row with no class loses to a classified row; V is preferred."""
    write_skiff(tmp_path, SKIFF_ROWS)
    catalog = skiff_types.get_skiff_catalog(tmp_path)
    star = catalog.cone(15.0, 10.0, 5.0)[0]
    assert star.spectral_type == "K1III"
    assert star.names == ("HD 100", "BD+10 1")
    assert star.row_count == 3
    assert star.magnitude == pytest.approx(6.2)
    assert star.magnitude_band == "V"


def test_skiff_newest_row_when_no_row_has_a_class_and_close_stars_stay_apart(tmp_path: Path) -> None:
    """With no class the newest row wins; a star 2 arcsec off stays apart."""
    write_skiff(tmp_path, SKIFF_ROWS)
    catalog = skiff_types.get_skiff_catalog(tmp_path)
    stars = catalog.cone(30.0, -20.0, 10.0)
    assert [star.spectral_type for star in stars] == ["G4", "M0"]
    assert stars[0].separation_arcsec <= stars[1].separation_arcsec


def test_skiff_literal_row_has_the_catalog_columns() -> None:
    """A row copied from the real file parses into the catalog's columns."""
    line = (
        "1943MKAtl.C......0M  gam Cas                      "
        "0 56 42.53 +60 43 00.3 T  2.4 V  B0IV                       "
        "1941 Jan 6, no em"
    )
    assert line == skiff_line("1943MKAtl.C......0M", "gam Cas", GAMMA_CAS_RA, GAMMA_CAS_DEC, "B0IV").replace(
        "B0IV                       remark", "B0IV                       1941 Jan 6, no em"
    )


def test_skiff_luminosity_class_pattern() -> None:
    """The class pattern accepts typed classes and refuses types without."""
    import re

    pattern = re.compile(skiff_types._LUMINOSITY_CLASS_PATTERN)
    for with_class in ("B0IV", "B0.5IVep", "B0.5II/Ve", "K5 III", "A0Va", "G2 Ib-II", "M1.5Iab", "sdB5 V"):
        assert pattern.match(with_class), with_class
    for without_class in ("em", "B0ne", "K2", "A0p", "F5", "M"):
        assert not pattern.match(without_class), without_class


def test_skiff_cache_is_reused_and_rebuilt_when_the_file_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second load reads the cache; a changed file is parsed again."""
    path = write_skiff(tmp_path, SKIFF_ROWS)
    skiff_types.get_skiff_catalog(tmp_path)
    assert column_cache.cache_folder(path).is_dir()

    def refuse(_path: Path) -> None:
        """Fail if the file is parsed.

        Raises
        ------
        AssertionError
            Always.
        """
        raise AssertionError("the file was parsed instead of reading the cache")

    skiff_types._loaded.clear()
    monkeypatch.setattr(skiff_types, "build_skiff_columns", refuse)
    cached = skiff_types.get_skiff_catalog(tmp_path)
    assert cached.cone(GAMMA_CAS_RA_DEG, GAMMA_CAS_DEC_DEG, 5.0)[0].spectral_type == "B0IV"

    monkeypatch.undo()
    skiff_types._loaded.clear()
    changed = [row.replace("B0IV  ", "B1V   ") for row in SKIFF_ROWS]
    path.write_text("\n".join(changed) + "\n", encoding="utf-8")
    os.utime(path, ns=(1, path.stat().st_mtime_ns + 5_000_000_000))
    rebuilt = skiff_types.get_skiff_catalog(tmp_path)
    assert rebuilt.cone(GAMMA_CAS_RA_DEG, GAMMA_CAS_DEC_DEG, 5.0)[0].spectral_type == "B1V"


def test_missing_files_give_none(tmp_path: Path) -> None:
    """A catalog that is not on the disk gives None, not an error."""
    assert skiff_types.get_skiff_catalog(tmp_path) is None
    assert iau_star_names.get_iau_star_names(tmp_path) is None
    assert vsx_variables.get_vsx_catalog(tmp_path) is None


IAU_HEADER = "# IAU Catalog of Star Names (IAU-CSN)\n#(1)  (2)  (3)  (16)\n"
IAU_TEXT = IAU_HEADER + "\n".join([
    f"{'Absolutno':<18}{'Absolutno':<18}{'XO-5':<13}{'_':<6}{'_':<6}Lyn _    _          "
    f"11.95  G      _      _ 116.716506  39.094572 2019-12-17",
    f"{'Alula Australis':<18}{'Alula Australis':<18}{'HR 4375':<13}{'ksi':<6}{'\u03be':<6}UMa Aa   "
    f"11182+3132  4.41  V  55203  98231 169.545423  31.529161 2016-07-20",
    f"{'Vega':<18}{'Vega':<18}{'HR 7001':<13}{'alf':<6}{'\u03b1':<6}Lyr _    "
    f"18369+3846  0.03  V  91262 172167 279.234735  38.783689 2016-06-30",
])
IAU_TEXT += "\n"


def test_iau_reads_vega_and_rows_with_missing_ids(tmp_path: Path) -> None:
    """Vega gives name, ids, position and magnitude; missing ids are None."""
    path = tmp_path / iau_star_names.IAU_RELATIVE_PATH
    path.parent.mkdir(parents=True)
    path.write_text(IAU_TEXT, encoding="utf-8")
    names = iau_star_names.get_iau_star_names(tmp_path)
    vega = names.cone(279.2347, 38.7837, 5.0)
    assert [star.proper_name for star in vega] == ["Vega"]
    assert (vega[0].hip, vega[0].hd, vega[0].bayer, vega[0].constellation) == (91262, 172167, "alf", "Lyr")
    assert vega[0].magnitude == pytest.approx(0.03) and vega[0].magnitude_band == "V"
    absolutno = names.cone(116.7165, 39.0946, 5.0)[0]
    assert absolutno.hip is None and absolutno.hd is None and absolutno.bayer == ""
    assert len(iau_star_names.parse_iau_star_names(IAU_TEXT)) == 3
    assert names.cone(0.0, 0.0, 60.0) == []


VSX_HEADER = (
    "#OID,Name,VarFlag,RAdeg,DEdeg,Type,LimitFlagOnMax,MagMax,MaxUncertaintyFlag,MaxPassband,MinIsAmplitude,"
    "LimitFlagOnMin,MagMin,MinUncertaintyFlag,MinPassband,Epoch,EpochUncertaintyFlag,LimitFlagOnPeriod,Period,"
    "PeriodUncertaintyFlag,SpectralType"
)
VSX_ROWS = [
    '1,"gam Cas",0,14.17721,60.71675,GCAS+X+LERI:,,1.6,,V,,,3.0,,V,,,,1.21598,,"B0.5IVe"',
    '2,"V0001 Cas, close pair",1,14.17900,60.71700,EA,,12.5,,CV,Y,,0.8,,CV,2450000.5,,,2.5,:,',
    "3,Constant Star,2,14.17730,60.71680,L,,10.0,,V,,,10.1,,V,,,,,,",
    "4,Duplicate Star,3,14.17740,60.71690,L,,10.0,,V,,,10.1,,V,,,,,,",
    "5,Far Variable,0,200.00000,-30.00000,RRAB,,9.5,,V,,,10.5,,V,,,,0.5,,",
]


def write_vsx(folder: Path, rows: list[str]) -> Path:
    """Write a VSX file into a catalogs folder.

    Parameters
    ----------
    folder : `pathlib.Path`
        The catalogs folder.
    rows : `list` [`str`]
        The data rows.

    Returns
    -------
    path : `pathlib.Path`
        The file.
    """
    path = folder / vsx_variables.VSX_RELATIVE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([VSX_HEADER, *rows]) + "\n", encoding="utf-8")
    return path


def test_vsx_cone_search_drops_constant_and_duplicate_rows(tmp_path: Path) -> None:
    """A cone gives real variables nearest first and no flag 2 or 3 rows."""
    path = write_vsx(tmp_path, VSX_ROWS)
    catalog = vsx_variables.get_vsx_catalog(tmp_path)
    assert (catalog.row_count, catalog.star_count) == (5, 3)
    stars = catalog.cone(14.17721, 60.71675, 30.0)
    assert [star.name for star in stars] == ["gam Cas", "V0001 Cas, close pair"]
    gamma = stars[0]
    assert gamma.variability_type == "GCAS+X+LERI:"
    assert (gamma.magnitude_maximum, gamma.magnitude_minimum, gamma.maximum_band) == (1.6, 3.0, "V")
    assert gamma.period_days == pytest.approx(1.21598) and gamma.spectral_type == "B0.5IVe"
    pair = stars[1]
    assert pair.magnitude_minimum_is_amplitude and pair.period_days == pytest.approx(2.5) and pair.oid == 2
    far = catalog.cone(200.0, -30.0, 1.0)
    assert [star.name for star in far] == ["Far Variable"] and far[0].period_days == pytest.approx(0.5)
    assert far[0].spectral_type == "" and far[0].variability_flag == 0
    assert column_cache.read_column_cache(path, vsx_variables.CACHE_FORMAT) is not None


def test_vsx_cache_is_rebuilt_when_the_file_changes(tmp_path: Path) -> None:
    """A changed VSX file is parsed again and the new rows are found."""
    path = write_vsx(tmp_path, VSX_ROWS[:1])
    assert vsx_variables.get_vsx_catalog(tmp_path).star_count == 1
    write_vsx(tmp_path, VSX_ROWS)
    os.utime(path, ns=(1, path.stat().st_mtime_ns + 5_000_000_000))
    assert vsx_variables.get_vsx_catalog(tmp_path).star_count == 3


def test_sky_index_cone_wraps_across_zero_right_ascension() -> None:
    """A cone finds rows across the 0/360 degree edge, nearest first."""
    ra = np.array([359.9999, 0.0002, 180.0, 0.0])
    dec = np.array([10.0, 10.0, 10.0, 80.0])
    index = SkyIndex.build(ra, dec)
    rows, separations = index.cone(0.0, 10.0, 2.0)
    assert list(rows) == [0, 1]
    assert separations[0] < separations[1] <= 2.0
    assert len(index.cone(0.0, 10.0, 0.1)[0]) == 0
    assert list(SkyIndex.from_arrays(index.as_arrays()).cone(180.0, 10.0, 1.0)[0]) == [2]


def test_packed_strings_round_trip_and_join() -> None:
    """Packed text columns give each row back, also after joining pieces."""
    first = column_cache.pack_strings(["alpha", "", "βeta"])
    second = column_cache.pack_strings(["gamma"])
    blob, offsets = column_cache.join_packed_strings([first, second])
    column = column_cache.StringColumn({"x_blob": blob, "x_offsets": offsets}, "x")
    assert [column[i] for i in range(4)] == ["alpha", "", "βeta", "gamma"]
