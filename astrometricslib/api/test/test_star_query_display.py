"""Tests for the display features of the star catalog and the star overlay.

These cover what the app's star browser, class browser and image overlay
need from the library: single-frame detections hidden by default, the search
and photometry filters, the "most useful first" and "best spectrum match
first" orders, the per-target counts (`StellarCatalog.query` and its
counts), and stars placed in pixels on a target's image
(`place_target_stars`, the owner of `Visualization.get_star_overlay`).
Each test runs against a real `CatalogAccess` over an empty temporary
library.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib.api.stars import StellarCatalog
from astrometricslib.api.test.star_library_support import (
    GRATING_FILTER,
    IMAGING_FILTER,
    SETUP_ID,
    catalog_values,
    make_catalog,
    measured_star,
    save_stars,
    with_classification_rms,
    write_detections,
)
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.star_catalog import StarOverlay
from astrometricslib.models.stellar_source import StellarObject, has_catalog_magnitude
from astrometricslib.models.target import Target
from astrometricslib.pipelines.shared.star_catalog_queries import is_unresolved_detection
from astrometricslib.pipelines.shared.star_overlay import place_target_stars
from astrometricslib.test.synthetic.sky_map import tan_sky_map

DETECTION_ID = "M13:2026-05-01:100:30:Star_7"
M13 = Target(id="M 13")


def _ids(page: object) -> list[str]:
    """List the ids of a page of stars.

    Returns
    -------
    ids : `list` [`str`]
        The ids, in the page's order.
    """
    return [star.id for star in page]


def _overlay(
    catalog: StellarCatalog, target_id: str, image_path: str | None = None, limit: int | None = None
) -> StarOverlay:
    """Place a target's stars on an image through the overlay owner.

    Returns
    -------
    overlay : `StarOverlay`
        The placed stars and the reason when there are none.
    """
    return place_target_stars(
        catalog._catalog_access, Target(id=target_id), image_path=image_path, limit=limit
    )


@pytest.fixture
def spectrum_of(make_spectrum: Callable[..., Any]) -> Callable[..., Any]:
    """Give a function that builds a spectrum of our own for a star of M 13.

    Returns
    -------
    make : `~collections.abc.Callable`
        ``make(spectral_type, rms=None, target_id="M 13")`` builds the
        spectrum, with the classification RMS when one is given.
    """

    def make(spectral_type: str, rms: float | None = None, target_id: str = "M 13") -> Any:
        """Build one spectrum.

        Parameters
        ----------
        spectral_type : `str`
            The type our classifier gave.
        rms : `float`, optional
            The classification RMS.
        target_id : `str`, optional
            The target of the stack.

        Returns
        -------
        spectrum : `StellarSpectrum`
            The spectrum.
        """
        spectrum = make_spectrum(
            target_id=target_id,
            configuration_id=SETUP_ID,
            filter_name=GRATING_FILTER,
            spectral_type=spectral_type,
        )
        return spectrum if rms is None else with_classification_rms(spectrum, rms)

    return make


@pytest.fixture
def catalog(
    tmp_path: Path, make_light_curve: Callable[..., Any], spectrum_of: Callable[..., Any]
) -> StellarCatalog:
    """Make a catalog with a mix of stars in target M 13.

    Returns
    -------
    catalog : `StellarCatalog`
        Holds a single-frame detection, a position-only star, stars with and
        without spectra or photometry, and stars with and without a catalog
        magnitude. Our own spectrum types differ from the catalog's.
    """
    catalog = make_catalog(tmp_path, ["M 13", "NGC 1"])

    def star(star_id: str, name: str, ra: float, dec: float, **fields: Any) -> StellarObject:
        """Build one star of M 13 unless told otherwise.

        Returns
        -------
        star : `StellarObject`
            The star.
        """
        return measured_star(make_light_curve, star_id, ra, dec, name=name, **fields)

    save_stars(
        catalog,
        [
            star(
                "HD 1",
                "Alpha",
                250.40,
                36.46,
                points=0,
                spectra=[spectrum_of("G2", 0.04)],
                catalog=catalog_values(250.40, 36.46, magnitude=9.0, spectral_type="K0"),
            ),
            star(
                "HD 2",
                "Beta",
                250.41,
                36.47,
                catalog=catalog_values(250.41, 36.47, magnitude=6.0, spectral_type="G8III"),
            ),
            star("HD 3", "Gamma", 250.42, 36.45, points=0, spectra=[spectrum_of("G5", 0.02)]),
            star("FIELD_J1", "", 250.43, 36.44),
            star(DETECTION_ID, "", 250.44, 36.43, points=0, spectra=[spectrum_of("G0")]),
            star(
                "HD 9",
                "Far",
                10.0,
                5.0,
                target_ids=["NGC 1"],
                points=0,
                spectra=[spectrum_of("K1", target_id="NGC 1")],
                catalog=catalog_values(10.0, 5.0, magnitude=5.0),
            ),
        ],
    )
    return catalog


def test_single_frame_detections_are_recognized_by_id() -> None:
    """Only ids ending in ':Star_<n>' are single-frame detections."""
    assert is_unresolved_detection(DETECTION_ID)
    assert not is_unresolved_detection("Star_12")
    assert not is_unresolved_detection("HD 1234")


def test_single_frame_detections_are_hidden_unless_asked_for(catalog: StellarCatalog) -> None:
    """The default hides detections; include_unresolved brings them back."""
    hidden = _ids(catalog.query(target=M13))
    shown = _ids(catalog.query(target=M13, include_unresolved=True))

    assert DETECTION_ID not in hidden
    assert DETECTION_ID in shown


def test_class_counts_skip_single_frame_detections(catalog: StellarCatalog) -> None:
    """The class counts follow our own spectra and skip detections."""
    counts = {row.spectral_class: row.count for row in catalog.count_by_class()}
    with_detections = catalog.count_by_class(include_unresolved=True)

    assert counts == {"G": 2, "K": 1}
    assert {row.spectral_class: row.count for row in with_detections}["G"] == 3


def test_target_counts_report_stars_and_data_per_target(catalog: StellarCatalog) -> None:
    """Each target gets its star count and spectra and photometry marks."""
    counts = {entry.target_id: entry for entry in catalog.count_by_target()}

    assert counts["M 13"].star_count == 4
    assert counts["M 13"].has_spectra and counts["M 13"].has_photometry
    assert counts["NGC 1"].model_dump(by_alias=True) == {
        "targetId": "NGC 1",
        "starCount": 1,
        "hasSpectra": True,
        "hasPhotometry": False,
    }


def test_search_and_photometry_filters(catalog: StellarCatalog) -> None:
    """Search matches id or name text; has_photometry keeps light curves."""
    assert _ids(catalog.query(text="gam")) == ["HD 3"]
    assert _ids(catalog.query(text="hd ")) == ["HD 1", "HD 2", "HD 3", "HD 9"]
    assert _ids(catalog.query(has_photometry=True)) == ["FIELD_J1", "HD 2"]


def test_stars_say_whether_the_catalog_gave_a_magnitude(catalog: StellarCatalog) -> None:
    """A star the catalog gave no magnitude is not a catalog-magnitude star."""
    stars = {star.id: star for star in catalog.query(target=M13)}

    assert stars["HD 2"].catalog.mag == pytest.approx(6.0)
    assert stars["HD 3"].catalog is None
    assert stars["FIELD_J1"].catalog is None


def test_catalog_magnitude_rule() -> None:
    """The rule rejects missing, zero, instrumental and non-number values."""
    assert has_catalog_magnitude(6.5)
    assert has_catalog_magnitude(-1.4)
    for value in (None, "", 0, 0.0, -12.0, float("nan"), True):
        assert not has_catalog_magnitude(value)


def test_useful_order_puts_spectra_names_photometry_then_brightness_first(catalog: StellarCatalog) -> None:
    """Spectra first, then named stars, then photometry, then brightest."""
    ids = _ids(catalog.query(target=M13, order_by="useful"))

    assert ids == ["HD 1", "HD 3", "HD 2", "FIELD_J1"]


def test_match_order_ranks_by_spectrum_match(catalog: StellarCatalog) -> None:
    """The best-matched star comes first; each star carries its difference."""
    stars = list(catalog.query(spectral_class="G", order_by="match"))

    assert [star.id for star in stars] == ["HD 3", "HD 1"]
    assert [star.spectrum.quality.classification_rms.value for star in stars] == [0.02, 0.04]


def test_bad_orders_and_overlay_arguments_are_refused(catalog: StellarCatalog) -> None:
    """An unknown order, a missing target or a bad overlay limit raises."""
    with pytest.raises(InvalidArgumentError, match="order"):
        catalog.query(order_by="brightest")
    with pytest.raises(InvalidArgumentError, match="Target"):
        place_target_stars(catalog._catalog_access, "M 13")
    with pytest.raises(InvalidArgumentError, match="limit"):
        _overlay(catalog, "M 13", limit=0)


def _write_reference_image(path: Path, plate_solved: bool = True) -> None:
    """Write a 200 by 100 pixel FITS image whose WCS centers on M 13's stars.

    Parameters
    ----------
    path : `pathlib.Path`
        Where to write the image.
    plate_solved : `bool`, optional
        Whether the header carries the plate-solve card. `False` makes a
        header with a pointing guess only.
    """
    wcs = tan_sky_map(250.42, 36.45, (100.0, 50.0), degrees_per_pixel=0.00005)
    header = wcs.to_header()
    if plate_solved:
        header["PLTSOLVD"] = (True, "sky map written by a plate solve")
    fits.PrimaryHDU(data=np.zeros((100, 200), dtype=np.float32), header=header).writeto(path)


def _write_plain_image(path: Path, width: int, height: int) -> None:
    """Write a FITS image of the given size that has no WCS.

    Parameters
    ----------
    path : `pathlib.Path`
        Where to write the image.
    width, height : `int`
        The image size in pixels.
    """
    fits.PrimaryHDU(data=np.zeros((height, width), dtype=np.float32)).writeto(path)


def _overlay_catalog(
    tmp_path: Path,
    image: Path,
    make_light_curve: Callable[..., Any],
    stars: list[StellarObject] | None = None,
) -> StellarCatalog:
    """Build a catalog whose M 13 imaging stack is an image file.

    Parameters
    ----------
    tmp_path : `pathlib.Path`
        A folder for the library.
    image : `pathlib.Path`
        The stack's image file.
    make_light_curve : `~collections.abc.Callable`
        The conftest fixture that builds a light curve.
    stars : `list` [`StellarObject`], optional
        The stars to save. By default one star at the image's WCS center.

    Returns
    -------
    catalog : `StellarCatalog`
        The catalog.
    """
    catalog = make_catalog(tmp_path, ["M 13"], {IMAGING_FILTER: str(image)})
    save_stars(catalog, stars or [measured_star(make_light_curve, "HD 3", 250.42, 36.45, name="Gamma")])
    return catalog


def test_overlay_places_stars_through_the_image_wcs(
    tmp_path: Path, make_light_curve: Callable[..., Any]
) -> None:
    """Stars inside the image get pixel positions from our sky positions."""
    image = tmp_path / "m13_stack.fits"
    _write_reference_image(image)
    stars = [
        measured_star(make_light_curve, "HD 3", 250.42, 36.45, name="Gamma"),
        measured_star(make_light_curve, "HD 1", 250.40, 36.46, name="Alpha"),
    ]
    catalog = _overlay_catalog(tmp_path, image, make_light_curve, stars)

    overlay = _overlay(catalog, "M_13", limit=10).stars

    assert [star.id for star in overlay] == ["HD 3"]
    placed = overlay[0]
    assert placed.x == pytest.approx(100.0, abs=0.2)
    assert placed.y == pytest.approx(50.0, abs=0.2)
    assert placed.model_dump(by_alias=True)["referenceWidth"] == 200
    assert placed.reference_height == 100


def test_overlay_uses_detection_centers_when_the_image_has_no_wcs(
    tmp_path: Path, make_light_curve: Callable[..., Any]
) -> None:
    """Without a WCS, a star uses the center the star finder measured."""
    stack = tmp_path / "only_stack.fits"
    _write_plain_image(stack, 300, 150)
    stars = [
        measured_star(
            make_light_curve,
            "HD 5",
            250.4,
            36.4,
            name="Delta",
            catalog=catalog_values(250.4, 36.4, magnitude=7.0),
        ),
        measured_star(make_light_curve, "HD 6", 250.5, 36.5, name="Unplaced"),
    ]
    catalog = _overlay_catalog(tmp_path, stack, make_light_curve, stars)
    write_detections(catalog, "M 13", IMAGING_FILTER, {"HD 5": (12.25, 40.0)}, radius_px=3.5)

    answer = _overlay(catalog, "M 13", image_path=str(stack))

    assert [(star.id, star.x, star.y, star.radius_px) for star in answer.stars] == [("HD 5", 13.2, 41.0, 3.5)]
    assert answer.stars[0].is_catalog_identified
    assert answer.reason is None


def test_overlay_follows_the_named_image_not_the_current_stack(
    tmp_path: Path, make_light_curve: Callable[..., Any]
) -> None:
    """A named image with a WCS places the stars through that WCS and size."""
    current_stack = tmp_path / "current_stack.fits"
    _write_plain_image(current_stack, 300, 150)
    shown = tmp_path / "shown_stack.fits"
    _write_reference_image(shown)
    catalog = _overlay_catalog(tmp_path, current_stack, make_light_curve)

    overlay = _overlay(catalog, "M 13", image_path=str(shown)).stars

    assert [star.id for star in overlay] == ["HD 3"]
    assert overlay[0].x == pytest.approx(100.0, abs=0.2)
    assert (overlay[0].reference_width, overlay[0].reference_height) == (200, 100)


def test_overlay_ignores_detection_centers_of_another_image(
    tmp_path: Path, make_light_curve: Callable[..., Any]
) -> None:
    """An image that is no stack gets no detection centers; a reason shows."""
    current_stack = tmp_path / "current_stack.fits"
    _write_plain_image(current_stack, 300, 150)
    other = tmp_path / "other_image.fits"
    _write_plain_image(other, 600, 400)
    catalog = _overlay_catalog(tmp_path, current_stack, make_light_curve)
    write_detections(catalog, "M 13", IMAGING_FILTER, {"HD 3": (12.25, 40.0)})

    answer = _overlay(catalog, "M 13", image_path=str(other))

    assert answer.stars == ()
    assert answer.reason == "No sky solution for this image yet"


def test_overlay_does_not_trust_detection_centers_of_a_turned_stack(
    tmp_path: Path, make_light_curve: Callable[..., Any]
) -> None:
    """A stack turned by a quarter turn places no star by its centers."""
    stack = tmp_path / "turned_stack.fits"
    fits.PrimaryHDU(data=np.zeros((150, 300), dtype=np.float32), header=fits.Header({"QTURN": 1})).writeto(
        stack
    )
    catalog = _overlay_catalog(tmp_path, stack, make_light_curve)
    write_detections(catalog, "M 13", IMAGING_FILTER, {"HD 3": (12.25, 40.0)})

    answer = _overlay(catalog, "M 13", image_path=str(stack))

    assert answer.stars == ()
    assert answer.reason == "No sky solution for this image yet"


def test_overlay_does_not_draw_on_a_header_that_is_only_a_pointing_guess(
    tmp_path: Path, make_light_curve: Callable[..., Any]
) -> None:
    """A sky map with no plate-solve mark places no stars and says why."""
    guess = tmp_path / "guess_image.fits"
    _write_reference_image(guess, plate_solved=False)
    other = tmp_path / "other_stack.fits"
    _write_plain_image(other, 600, 400)
    catalog = _overlay_catalog(tmp_path, other, make_light_curve)

    answer = _overlay(catalog, "M 13", image_path=str(guess))

    assert answer.stars == ()
    assert answer.reason == "Header pointing only, not plate-solved"


def test_overlay_reads_fit_and_fts_files_in_any_case(
    tmp_path: Path, make_light_curve: Callable[..., Any]
) -> None:
    """The file ending may be .fit, .FTS or .fits."""
    current = tmp_path / "current.fits"
    _write_plain_image(current, 300, 150)
    catalog = _overlay_catalog(tmp_path, current, make_light_curve)
    for name in ("shown.fit", "shown2.FTS", "shown3.FITS"):
        shown = tmp_path / name
        _write_reference_image(shown)

        overlay = _overlay(catalog, "M 13", image_path=str(shown)).stars

        assert [star.id for star in overlay] == ["HD 3"], name


def test_catalog_magnitude_filter_in_a_region(catalog: StellarCatalog) -> None:
    """A region search can keep only stars the catalog gave a magnitude."""
    ids = _ids(catalog.query(ra_deg=250.42, dec_deg=36.45, radius_deg=0.5, has_catalog_magnitude=True))
    others = _ids(catalog.query(ra_deg=250.42, dec_deg=36.45, radius_deg=0.5, has_catalog_magnitude=False))

    assert ids == ["HD 1", "HD 2"]
    assert others == ["FIELD_J1", "HD 3"]


def test_overlay_never_labels_clusters_or_field_detections(
    tmp_path: Path, make_light_curve: Callable[..., Any]
) -> None:
    """Catalog clusters, single-frame detections and Star_ ids get no label."""
    stack = tmp_path / "stack.fits"
    _write_plain_image(stack, 300, 150)
    cluster_catalog = catalog_values(250.4, 36.4, object_types=("GlC",))
    stars = [
        measured_star(make_light_curve, "M_13_Cluster", 250.4, 36.4, catalog=cluster_catalog),
        measured_star(make_light_curve, "M 13:2026-01-14:0:0:Star_42", 250.41, 36.41),
        measured_star(make_light_curve, "Star_99", 250.42, 36.42),
        measured_star(make_light_curve, "FIELD_J249.7726+35.4880", 250.43, 36.43),
    ]
    catalog = _overlay_catalog(tmp_path, stack, make_light_curve, stars)
    write_detections(catalog, "M 13", IMAGING_FILTER, {star.id: (50.0, 60.0) for star in stars})

    overlay = _overlay(catalog, "M 13", image_path=str(stack)).stars

    assert [star.id for star in overlay] == ["FIELD_J249.7726+35.4880"]


def test_overlay_puts_catalog_identified_stars_first_and_respects_the_limit(
    tmp_path: Path, make_light_curve: Callable[..., Any], spectrum_of: Callable[..., Any]
) -> None:
    """A star with our spectrum outranks field stars, and the limit cuts."""
    stack = tmp_path / "stack.fits"
    _write_plain_image(stack, 1000, 800)
    stars = [measured_star(make_light_curve, f"FIELD_J{n}", 250.0 + n * 0.01, 36.0) for n in range(10)]
    identified = measured_star(
        make_light_curve,
        "TYC 1234",
        250.5,
        36.5,
        name="HD 149757",
        spectra=[spectrum_of("O9.5V")],
        catalog=catalog_values(250.5, 36.5, magnitude=2.56),
    )
    catalog = _overlay_catalog(tmp_path, stack, make_light_curve, [*stars, identified])
    centers = {star.id: (float(n), float(n)) for n, star in enumerate(stars)}
    centers["TYC 1234"] = (800.0, 600.0)
    write_detections(catalog, "M 13", IMAGING_FILTER, centers)

    overlay = _overlay(catalog, "M 13", image_path=str(stack), limit=3).stars

    assert [star.id for star in overlay] == ["TYC 1234", "FIELD_J0", "FIELD_J1"]
    assert overlay[0].spectral_type == "O9.5V"
    assert overlay[0].model_dump(by_alias=True)["isCatalogIdentified"] is True
