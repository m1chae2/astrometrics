"""Tests for the spectral-line filter ``feature`` of `StellarCatalog.query`.

A real library on disk holds stars whose spectra show lines with different
verdicts. The tests check that a detected or possible line matches and a
``not_seen`` one does not, that only the best spectrum counts, the one-time
fill of an older library, the write paths that keep the lines current, the
refusal of an unknown name and the count with ``limit=0``.
"""

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from astrometricslib._internal.drivers import library_tables
from astrometricslib._internal.drivers.library_tables import STAR_FEATURE_FILTER_NAMES
from astrometricslib.api.stars import StellarCatalog
from astrometricslib.api.test.star_library_support import make_catalog, measured_star, save_stars
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.stellar_spectrum import _features_table


def _with_lines(spectrum: Any, lines: dict[str, str]) -> Any:
    """Give a spectrum a features table with the named lines and verdicts.

    Parameters
    ----------
    spectrum : `StellarSpectrum`
        The spectrum to copy.
    lines : `dict` [`str`, `str`]
        The stored line name and its verdict.

    Returns
    -------
    spectrum : `StellarSpectrum`
        A copy whose ``features`` hold one row per line.
    """
    rows = [
        {
            "name": name,
            "rest_wavelength": 6563.0,
            "line_type": "absorption",
            "measured_wavelength": None,
            "depth": None,
            "depth_lower": None,
            "depth_upper": None,
            "equivalent_width": None,
            "equivalent_width_err": None,
            "significance": None,
            "p_value": None,
            "verdict": verdict,
            "blended_with": "",
            "flags": [],
        }
        for name, verdict in lines.items()
    ]
    return spectrum.model_copy(update={"features": _features_table(rows, p_value_method="control_windows")})


ALPHA = "Hydrogen Balmer series (H-alpha)"
BETA = "Hydrogen Balmer series (H-beta)"
CALCIUM = "Calcium II H & K"


@pytest.fixture
def catalog(
    tmp_path: Path, make_light_curve: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> StellarCatalog:
    """Build a library of five stars that show different lines.

    Returns
    -------
    catalog : `StellarCatalog`
        ``S ALPHA`` (H-alpha detected, H-beta not seen), ``S POSSIBLE``
        (H-alpha possible, Ca H&K detected), ``S NONE`` (every line not seen),
        ``S BEST`` (two spectra: the weaker shows H-alpha, the stronger
        H-beta) and ``S BARE`` (no spectrum).
    """
    catalog = make_catalog(tmp_path, ["M 13", "M 27"])

    def star(star_id: str, **fields: Any) -> Any:
        """Build one measured star.

        Returns
        -------
        star : `StellarObject`
            The star.
        """
        return measured_star(make_light_curve, star_id, 250.0, 36.0, target_ids=["M 13", "M 27"], **fields)

    def spectrum(lines: dict[str, str], **fields: Any) -> Any:
        """Build a spectrum that shows the lines.

        Returns
        -------
        spectrum : `StellarSpectrum`
            The spectrum.
        """
        return _with_lines(make_spectrum(**fields), lines)

    stars = [
        star("S ALPHA", spectra=[spectrum({ALPHA: "detected", BETA: "not_seen"}, target_id="M 13")]),
        star("S POSSIBLE", spectra=[spectrum({ALPHA: "possible", CALCIUM: "detected"}, target_id="M 13")]),
        star(
            "S NONE",
            spectra=[spectrum({ALPHA: "not_seen", BETA: "not_measurable"}, target_id="M 13")],
        ),
        star(
            "S BEST",
            spectra=[
                spectrum({ALPHA: "detected"}, target_id="M 13", signal_to_noise=10.0),
                spectrum({BETA: "possible"}, target_id="M 27", signal_to_noise=50.0),
            ],
        ),
        star("S BARE"),
    ]
    save_stars(catalog, stars)
    return catalog


def _ids(page: Any) -> list[str]:
    """List the ids of a page of summaries.

    Returns
    -------
    ids : `list` [`str`]
        The ids, in the page's order.
    """
    return [summary.id for summary in page]


def _rows(catalog: StellarCatalog) -> list[tuple[str, str, str]]:
    """Read the ``star_features`` rows with the star's id.

    Returns
    -------
    rows : `list` [`tuple`]
        ``(star id, feature, verdict)``, sorted.
    """
    connection = sqlite3.connect(catalog._catalog_access._database_path())
    try:
        return sorted(
            connection.execute(
                "SELECT s.id, f.feature, f.verdict FROM star_features f "
                "JOIN stellar_objects s USING (star_key)"
            ).fetchall()
        )
    finally:
        connection.close()


def test_detected_and_possible_match_and_not_seen_does_not(catalog: StellarCatalog) -> None:
    """Detected or possible lines match; not_seen and not_measurable do not."""
    assert _ids(catalog.query(feature="H-alpha")) == ["S ALPHA", "S POSSIBLE"]
    assert _ids(catalog.query(feature="Ca H&K")) == ["S POSSIBLE"]
    assert _ids(catalog.query(feature="H-beta")) == ["S BEST"]
    assert _ids(catalog.query(feature="Mg b")) == []


def test_only_the_best_spectrum_counts(catalog: StellarCatalog) -> None:
    """A weaker spectrum's H-alpha is ignored when a stronger one exists."""
    assert "S BEST" not in _ids(catalog.query(feature="H-alpha"))
    assert _ids(catalog.query(feature="H-beta")) == ["S BEST"]


def test_name_case_is_ignored_and_combines_with_other_filters(catalog: StellarCatalog) -> None:
    """The name is not case sensitive and works with the other filters."""
    assert _ids(catalog.query(feature="h-ALPHA")) == ["S ALPHA", "S POSSIBLE"]
    assert _ids(catalog.query(feature="H-alpha", text="possible")) == ["S POSSIBLE"]
    assert _ids(catalog.query(feature="H-alpha", has_spectra=False)) == []


def test_unknown_name_is_refused_with_the_valid_names(catalog: StellarCatalog) -> None:
    """A name that is no known line raises and lists the valid names."""
    with pytest.raises(InvalidArgumentError) as error:
        catalog.query(feature="Lyman alpha")
    for name in STAR_FEATURE_FILTER_NAMES:
        assert name in str(error.value)
    assert STAR_FEATURE_FILTER_NAMES == (
        "H-alpha",
        "H-beta",
        "H-gamma",
        "H-delta",
        "Ca H&K",
        "Mg b",
        "Na D",
        "G band (CH)",
    )


def test_count_is_a_query_with_limit_zero(catalog: StellarCatalog) -> None:
    """``limit=0`` counts the stars with the line and lists none."""
    page = catalog.query(feature="H-alpha", limit=0)
    assert page.items == ()
    assert page.total == 2


def test_write_path_keeps_the_lines_current(
    catalog: StellarCatalog, make_spectrum: Callable[..., Any]
) -> None:
    """A new best spectrum replaces the lines; deleting the star drops them."""
    star = catalog.get("S ALPHA")
    catalog.update(
        star, spectra=[_with_lines(make_spectrum(target_id="M 13", job_id="job-2"), {BETA: "detected"})]
    )
    assert _ids(catalog.query(feature="H-alpha")) == ["S POSSIBLE"]
    assert "S ALPHA" in _ids(catalog.query(feature="H-beta"))
    star = catalog.get("S ALPHA")
    catalog.delete(star, token=catalog.delete(star).token)
    assert all(star_id != "S ALPHA" for star_id, _, _ in _rows(catalog))


def test_older_library_is_filled_once_and_safely(catalog: StellarCatalog) -> None:
    """An older library gets the table filled from its stored spectra."""
    before = _rows(catalog)
    assert ("S POSSIBLE", "Ca H&K", "detected") in before
    database_path = catalog._catalog_access._database_path()
    connection = sqlite3.connect(database_path)
    connection.execute("DROP TABLE star_features")
    connection.commit()
    connection.close()
    library_tables.forget_checked_databases()

    assert _ids(catalog.query(feature="H-alpha")) == ["S ALPHA", "S POSSIBLE"]
    assert _rows(catalog) == before
    library_tables.forget_checked_databases()
    assert _ids(catalog.query(feature="H-alpha")) == ["S ALPHA", "S POSSIBLE"]
    assert _rows(catalog) == before


def test_old_name_of_the_g_band_is_mapped() -> None:
    """The name older spectra use for the G band gives the short name."""
    assert library_tables.STAR_FEATURE_NAMES["CH and iron blend (G band)"] == "G band (CH)"
