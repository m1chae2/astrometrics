"""Tests for the star lookup, `StellarCatalog.query`, over a plain library.

A real library of 30 stars checks the paging, a sky circle with a magnitude
limit, the data filters and the errors, and the class counts of
`StellarCatalog.count_by_class`. The filters that answer the four user
questions (a target, a class, variable, emission) are in
`test_star_query_summaries`.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord

from astrometricslib.api.stars import StellarCatalog
from astrometricslib.api.test.star_library_support import (
    catalog_values,
    make_catalog,
    measured_star,
    save_stars,
)
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.quality.measurement import MeasurementStatus
from astrometricslib.models.quality.quality_entry import QualityEntry
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import (
    SpectrumClassification,
    StellarSpectrumQuality,
    build_stellar_spectrum,
)


@pytest.fixture
def catalog(
    tmp_path: Path, make_light_curve: Callable[..., Any], make_spectrum: Callable[..., Any]
) -> StellarCatalog:
    """Make a catalog over 30 stars.

    Returns
    -------
    catalog : `StellarCatalog`
        Stars S000 to S029 of target T 1, at right ascension ``n + 0.5``
        degrees on the equator. Star ``n`` has catalog magnitude ``n + 1``
        except S001, which has none; every fifth has a G2 spectrum.
    """
    catalog = make_catalog(tmp_path, ["T 1"])
    stars = [
        measured_star(
            make_light_curve,
            f"S{n:03d}",
            n + 0.5,
            0.0,
            target_ids=("T 1",),
            name=f"Star {n}",
            spectra=[make_spectrum(target_id="T 1", spectral_type="G2")] if n % 5 == 0 else None,
            catalog=None if n == 1 else catalog_values(n + 0.5, 0.0, magnitude=n + 1.0),
        )
        for n in range(30)
    ]
    save_stars(catalog, stars)
    return catalog


def _ids(page: Any) -> list[str]:
    """List the ids of a page of stars.

    Returns
    -------
    ids : `list` [`str`]
        The ids, in the page's order.
    """
    return [star.id for star in page]


def test_browse_pages_in_id_order(catalog: StellarCatalog) -> None:
    """With no filter the library is browsed in id order and paged."""
    first = catalog.query(limit=10)
    second = catalog.query(limit=10, offset=10)
    assert _ids(first) == [f"S{n:03d}" for n in range(10)]
    assert _ids(second)[0] == "S010"
    assert first.total == 30
    assert first.next_offset == 10
    assert len(catalog.query()) == 30


def test_circle_and_magnitude_filters_combine(catalog: StellarCatalog) -> None:
    """A circle keeps only stars within the magnitude bound."""
    centre = SkyCoord(10.5 * u.deg, 0.0 * u.deg)
    page = catalog.query(near=centre, radius=3.0 * u.deg, magnitude_max=11.0)
    assert _ids(page) == ["S008", "S009", "S010"]
    assert page.next_offset is None


def test_stars_without_a_magnitude_are_dropped_by_a_bound(catalog: StellarCatalog) -> None:
    """Giving a magnitude bound removes stars that have none."""
    assert _ids(catalog.query(magnitude_max=5.0)) == ["S000", "S002", "S003", "S004"]


def test_has_spectra_filters(catalog: StellarCatalog) -> None:
    """has_spectra keeps only stars with (or without) a spectrum."""
    assert _ids(catalog.query(has_spectra=True)) == ["S000", "S005", "S010", "S015", "S020", "S025"]
    assert catalog.query(has_spectra=False).total == 24


def test_a_limit_or_offset_out_of_range_is_refused(catalog: StellarCatalog) -> None:
    """A negative limit or offset raises; a wide circle is fine."""
    with pytest.raises(InvalidArgumentError, match="limit"):
        catalog.query(limit=-1)
    with pytest.raises(InvalidArgumentError, match="offset"):
        catalog.query(offset=-1)
    assert len(catalog.query(near=SkyCoord(10.5 * u.deg, 0.0 * u.deg), radius=90 * u.deg)) == 30


def test_bad_requests_are_errors(catalog: StellarCatalog) -> None:
    """A circle given in part, a radius of 0 or an unknown order is refused."""
    centre = SkyCoord(1 * u.deg, 0 * u.deg)
    bad_requests = [
        ({"radius": 1.0 * u.deg}, "near and radius"),
        ({"near": centre, "radius": 0.0 * u.deg}, "radius must be above 0"),
        ({"near": centre, "radius": 3.0 * u.s}, "radius must be an angle"),
        ({"order_by": "everything"}, "order_by must be"),
        ({"include": ["spectra"]}, "unexpected keyword"),
    ]
    for arguments, message in bad_requests:
        with pytest.raises((InvalidArgumentError, TypeError), match=message):
            catalog.query(**arguments)


def test_spectral_class_filter_and_counts(catalog: StellarCatalog) -> None:
    """Only the six stars with a class G spectrum of their own match G."""
    assert catalog.query(spectral_class="G2V").total == 6
    assert catalog.query(spectral_class="K").total == 0
    with pytest.raises(InvalidArgumentError, match="spectral_class must"):
        catalog.query(spectral_class="Z")
    counts = [entry.model_dump(by_alias=True) for entry in catalog.count_by_class()]
    assert counts == [{"spectralClass": "G", "label": "Yellow dwarfs", "count": 6}]


def test_analysis_detail_returns_short_records_not_raw_arrays() -> None:
    """A star's analysis record holds no wavelength list."""
    from astrometricslib.pipelines.shared.star_analysis import summarize_star

    rms = QualityEntry(value=0.06, status=MeasurementStatus.MEASURED, reason="", job_id="j")
    spectrum = build_stellar_spectrum(
        np.array([4000.0, 5000.0, 6000.0]),
        np.array([1.0, 2.0, 3.0]),
        np.array([0.1, 0.1, 0.1]),
        target_id="T 1",
        configuration_id="c",
        filter="x",
        job_id="j",
        classification=SpectrumClassification(spectral_type="A3V"),
        quality=StellarSpectrumQuality(classification_rms=rms),
    )
    star = StellarObject(id="S1", spectra=[spectrum])
    summary = summarize_star(star)
    assert summary["spectrum"]["points"] == 3
    assert summary["spectrum"]["own_type_percent_off"] == pytest.approx(6.0)
    assert "no_good_match" not in summary["spectrum"]
    assert "wavelengths" not in str(summary)
