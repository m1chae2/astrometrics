"""Purpose: Tests for the depth of the Gaia stars an image is matched against.

Description: The depth is predicted from the image header (see
`gaia_depth.predict_gaia_depth_from_header`). The faintest detected star's
G magnitude is estimated from the Gaia-matched stars only to check that
prediction: a fainter star records the flag ``gaia_depth_exceeded``. These
tests use stand-in Gaia stars, so no cache or network is needed.
"""

from typing import NamedTuple

import pytest
from astropy.io import fits

from astrometricslib.models.catalog_values import _GAIA_EPOCH, _SIMBAD_EPOCH, CatalogValues, _catalog_sky
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.astrometry.post_processing.assess_match_quality import assess_match_quality
from astrometricslib.pipelines.astrometry.processing import (
    gaia_field_matching,
    gaia_tile_queries,
    star_detection,
)
from astrometricslib.pipelines.astrometry.processing.gaia_depth import GaiaDepthPrediction
from astrometricslib.pipelines.astrometry.processing.star_identifier import StarIdentifier
from astrometricslib.pipelines.astrometry.test.gaia_field_fakes import use_field_stars

ZERO_POINT = 24.0


class Detected(NamedTuple):
    """The detected stars of a frame and the star finder's flux of each.

    Attributes
    ----------
    stars : `list` [`StellarObject`]
        The stars.
    fluxes : `list` [`float`]
        The flux of each star, in the same order.
    """

    stars: list[StellarObject]
    fluxes: list[float]


def make_star(flux: float, magnitude: float | None, catalog: str = "gaia") -> tuple[StellarObject, float]:
    """Build a detected star with a flux and maybe a catalog magnitude.

    Parameters
    ----------
    flux : `float`
        The measured flux.
    magnitude : `float` or `None`
        The catalog magnitude. `None` leaves the star unidentified.
    catalog : `str`, optional
        The catalog that matched the star: ``"gaia"`` (a G magnitude) or
        ``"simbad"`` (a V magnitude).

    Returns
    -------
    star : `StellarObject`
        The star.
    flux : `float`
        The flux, which the star does not hold itself.
    """
    star = StellarObject(id="s", name="s")
    if magnitude is not None:
        is_gaia = catalog == "gaia"
        star.catalog = CatalogValues(
            source="Gaia DR3" if is_gaia else "SIMBAD",
            job_id="",
            sky=_catalog_sky(10.0, 20.0, _GAIA_EPOCH if is_gaia else _SIMBAD_EPOCH),
            mag=magnitude,
            band="G" if is_gaia else "V",
            quality=assess_match_quality(catalog, 0.5),
        )
    return star, flux


def detected(pairs: list[tuple[StellarObject, float]]) -> Detected:
    """Put stars and their fluxes together.

    Parameters
    ----------
    pairs : `list` [`tuple` [`StellarObject`, `float`]]
        Each star with its flux (see `make_star`).

    Returns
    -------
    detected : `Detected`
        The stars and the fluxes.
    """
    return Detected([star for star, _ in pairs], [flux for _, flux in pairs])


def stars_with_depth(faintest_magnitude: float, matched_count: int = 6) -> Detected:
    """Build detections whose faintest star has a given magnitude.

    The matched stars (magnitudes 5.0, 5.5, ...) follow ``magnitude = 24 -
    2.5 log10(flux)``. One extra unmatched star is the faintest.

    Parameters
    ----------
    faintest_magnitude : `float`
        The magnitude of the faintest detection under that zero point.
    matched_count : `int`, optional
        How many catalog-matched stars to include.

    Returns
    -------
    detections : `Detected`
        The stars and their fluxes.
    """

    def flux_of(magnitude: float) -> float:
        """Invert the magnitude relation.

        Parameters
        ----------
        magnitude : `float`
            A magnitude under the test zero point.

        Returns
        -------
        flux : `float`
            The flux that gives the magnitude.
        """
        return float(10 ** ((ZERO_POINT - magnitude) / 2.5))

    matched = [make_star(flux_of(5.0 + 0.5 * index), 5.0 + 0.5 * index) for index in range(matched_count)]
    return detected([*matched, make_star(flux_of(faintest_magnitude), None)])


@pytest.mark.parametrize("faintest", [11.0, 16.0, 18.5, 22.0])
def test_the_estimate_is_the_faintest_detection_with_no_margin_or_clamp(faintest: float) -> None:
    """The estimate is the faintest star's magnitude, with no margin."""
    estimate = star_detection.estimate_faintest_detected_magnitude(*stars_with_depth(faintest))

    assert estimate == pytest.approx(faintest, abs=1e-6)


def test_too_few_matched_stars_gives_no_estimate() -> None:
    """With fewer than five identified stars there is no estimate to check."""
    stars = stars_with_depth(16.0, matched_count=star_detection.MINIMUM_STARS_FOR_DEPTH_ESTIMATE.default - 1)

    assert star_detection.estimate_faintest_detected_magnitude(*stars) is None
    assert gaia_tile_queries.GAIA_DEFAULT_MAGNITUDE_LIMIT.default == pytest.approx(18.0)


def test_a_star_without_a_flux_is_ignored_by_the_estimate() -> None:
    """A zero or missing flux cannot give a magnitude."""
    base = stars_with_depth(16.0)
    stars = Detected(
        [*base.stars, StellarObject(id="z", name="z"), StellarObject(id="x", name="x")],
        [*base.fluxes, 0.0, None],
    )

    assert star_detection.estimate_faintest_detected_magnitude(*stars) == pytest.approx(16.0, abs=1e-6)


def _identifier_with_depth(query_depth: float) -> StarIdentifier:
    """Build an identifier whose image predicted a given query depth.

    Parameters
    ----------
    query_depth : `float`
        The predicted depth.

    Returns
    -------
    identifier : `StarIdentifier`
        The identifier.
    """
    identifier = StarIdentifier.__new__(StarIdentifier)
    identifier.astrometry_flags = []
    identifier._sources_by_star = {}
    identifier.gaia_depth_prediction = GaiaDepthPrediction(
        query_depth=query_depth, limiting_magnitude=query_depth - 1.0, is_fallback=False, reason=""
    )
    return identifier


def _registered(identifier: StarIdentifier, detections: Detected) -> list[StellarObject]:
    """Give the identifier the star finder's flux of each star.

    Parameters
    ----------
    identifier : `StarIdentifier`
        The identifier, which keeps each star's finder row.
    detections : `Detected`
        The stars and their fluxes.

    Returns
    -------
    stars : `list` [`StellarObject`]
        The stars.
    """
    for star, flux in zip(detections.stars, detections.fluxes, strict=True):
        identifier._sources_by_star[id(star)] = (star, {"flux": flux})
    return detections.stars


def test_a_detection_fainter_than_the_query_depth_raises_the_flag() -> None:
    """A star fainter than the query depth means it was too shallow."""
    identifier = _identifier_with_depth(17.0)

    identifier._check_query_depth(_registered(identifier, stars_with_depth(18.0)))

    assert gaia_field_matching.FLAG_GAIA_DEPTH_EXCEEDED in identifier.astrometry_flags


def test_a_detection_inside_the_query_depth_raises_no_flag() -> None:
    """The flag stays off when every detection is brighter than the depth."""
    identifier = _identifier_with_depth(19.0)

    identifier._check_query_depth(_registered(identifier, stars_with_depth(18.0)))

    assert identifier.astrometry_flags == []


def test_the_tiles_are_filled_to_the_predicted_depth(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tiles are read to the depth predicted from the header."""
    calls = use_field_stars(monkeypatch)
    identifier = _identifier_with_depth(19.6)
    identifier.field_gaia_stars = None
    identifier.config = None

    identifier._prepare_field_gaia_stars(None, 100, 100)

    assert calls[0][0] == pytest.approx(19.6)


def test_without_a_header_the_default_depth_is_used() -> None:
    """With no prediction, the depth is `GAIA_DEFAULT_MAGNITUDE_LIMIT`."""
    identifier = StarIdentifier.__new__(StarIdentifier)
    identifier.gaia_depth_prediction = None

    assert identifier._gaia_query_depth() == pytest.approx(18.0)


def test_an_unknown_camera_gives_the_fallback_depth() -> None:
    """A header whose camera has no profile gives the default depth."""
    from astrometricslib.pipelines.astrometry.processing.gaia_depth import predict_gaia_depth_from_header

    header = fits.Header()
    header["INSTRUME"] = "No such camera"
    header["APTDIA"] = 75.0
    header["SCALE"] = 1.915
    header["EXPTIME"] = 14760.0
    header["STACKCNT"] = 123

    prediction = predict_gaia_depth_from_header(header)

    # An unknown camera has only the generic profile, which is not used.
    assert prediction.is_fallback
    assert prediction.reason == "no camera profile"


def test_simbad_v_magnitudes_do_not_set_the_g_estimate() -> None:
    """Stars SIMBAD named carry V, not G, so they give no zero point."""
    gaia_stars = stars_with_depth(16.0)
    simbad_stars = detected([
        make_star(flux, star.catalog.mag - 3.0, "simbad")
        for star, flux in zip(gaia_stars.stars, gaia_stars.fluxes, strict=True)
        if star.catalog is not None
    ])
    both = Detected([*gaia_stars.stars, *simbad_stars.stars], [*gaia_stars.fluxes, *simbad_stars.fluxes])

    assert star_detection.estimate_faintest_detected_magnitude(*simbad_stars) is None
    assert star_detection.estimate_faintest_detected_magnitude(*both) == pytest.approx(
        star_detection.estimate_faintest_detected_magnitude(*gaia_stars)
    )
