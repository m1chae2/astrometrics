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

from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from astrometricslib._internal.drivers.catalog_access import CatalogAccess
from astrometricslib._internal.drivers.test.library_measurement_support import (
    put_stars,
    seed_measurement_targets,
)
from astrometricslib.api.stars import StellarCatalog
from astrometricslib.foundation.config import AppConfiguration
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.star_catalog import StarOverlay
from astrometricslib.models.stellar_source import (
    PhotometryResult,
    SpectroscopyResult,
    StellarObject,
    has_catalog_magnitude,
)
from astrometricslib.models.target import StackConfigurationResult, Target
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


def _catalog(tmp_path: Path) -> StellarCatalog:
    """Build a star catalog over a fresh, empty library.

    Returns
    -------
    catalog : `StellarCatalog`
        A catalog whose storage is a real `CatalogAccess`.
    """
    library_path = tmp_path / "library"
    (library_path / "targets").mkdir(parents=True)
    (library_path / "frames").mkdir(parents=True)
    config = AppConfiguration()
    config.update_config({"Image Library": {"path": str(library_path)}})
    return StellarCatalog(config, CatalogAccess(config))


def _spectrum(rms: float | None = None) -> SpectroscopyResult:
    """Build a minimal measured spectrum.

    Returns
    -------
    spectrum : `SpectroscopyResult`
        One wavelength, with the given match difference.
    """
    return SpectroscopyResult(
        wavelengths_angstrom=[5000.0], intensities=[1.0], self_determined_spectral_type_rms=rms
    )


def _light_curve() -> PhotometryResult:
    """Build a minimal light curve.

    Returns
    -------
    light_curve : `PhotometryResult`
        One measured point.
    """
    return PhotometryResult(timestamps=["2026-05-01T03:00:00Z"], magnitudes=[11.2])


@pytest.fixture
def catalog(tmp_path: Path) -> StellarCatalog:
    """Make a catalog with a mix of stars in target M 13.

    Returns
    -------
    catalog : `StellarCatalog`
        Holds a single-frame detection, a position-only star, stars with and
        without spectra or photometry, and stars with real, zero and
        instrumental magnitudes.
    """
    catalog = _catalog(tmp_path)
    stars = [
        StellarObject(id="HD 1", name="Alpha", target_ids=["M 13"], ra=250.40, dec=36.46, magnitude=9.0),
        StellarObject(id="HD 2", name="Beta", target_ids=["M 13"], ra=250.41, dec=36.47, magnitude=6.0),
        StellarObject(id="HD 3", name="Gamma", target_ids=["M 13"], ra=250.42, dec=36.45, magnitude=0.0),
        StellarObject(id="FIELD_J1", name="", target_ids=["M 13"], ra=250.43, dec=36.44, magnitude=-12.5),
        StellarObject(id=DETECTION_ID, name="", target_ids=["M 13"], ra=250.44, dec=36.43, magnitude=8.0),
        StellarObject(id="HD 9", name="Far", target_ids=["NGC 1"], ra=10.0, dec=5.0, magnitude=5.0),
    ]
    stars[0].spectroscopy = _spectrum(0.04)
    stars[0].spectral_type = "G2V"
    stars[0].spectroscopy.self_determined_spectral_type = "G2"
    stars[1].photometry = _light_curve()
    stars[1].spectral_type = "G8III"
    stars[2].spectroscopy = _spectrum(0.02)
    stars[2].spectral_type = "G5"
    stars[2].spectroscopy.self_determined_spectral_type = "G5"
    stars[4].spectral_type = "G0"
    stars[5].spectral_type = "K1"
    # The light curve and spectra belong to frames and a stack of M 13.
    seed_measurement_targets(catalog._catalog_access._database_path(), ["M 13", "NGC 1"])
    put_stars(catalog._catalog_access, stars)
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
    """The class browser's counts leave detections out by default."""
    counts = {row.spectral_class: row.count for row in catalog.count_by_class()}
    with_detections = catalog.count_by_class(include_unresolved=True)

    assert counts == {"G": 3, "K": 1}
    assert {row.spectral_class: row.count for row in with_detections}["G"] == 4


def test_target_counts_report_stars_and_data_per_target(catalog: StellarCatalog) -> None:
    """Each target gets its star count and spectra and photometry marks."""
    counts = {entry.target_id: entry for entry in catalog.count_by_target()}

    assert counts["M 13"].star_count == 4
    assert counts["M 13"].has_spectra and counts["M 13"].has_photometry
    assert counts["NGC 1"].model_dump(by_alias=True) == {
        "targetId": "NGC 1",
        "starCount": 1,
        "hasSpectra": False,
        "hasPhotometry": False,
    }


def test_search_and_photometry_filters(catalog: StellarCatalog) -> None:
    """Search matches id or name text; has_photometry keeps light curves."""
    assert _ids(catalog.query(text="gam")) == ["HD 3"]
    assert _ids(catalog.query(text="hd ")) == ["HD 1", "HD 2", "HD 3", "HD 9"]
    assert _ids(catalog.query(has_photometry=True)) == ["HD 2"]


def test_stars_say_whether_the_magnitude_is_a_catalog_one(catalog: StellarCatalog) -> None:
    """Zero and instrumental magnitudes are not catalog magnitudes."""
    stars = {star.id: star for star in catalog.query(target=M13)}

    assert stars["HD 2"].has_catalog_magnitude is True
    assert stars["HD 3"].has_catalog_magnitude is False
    assert stars["FIELD_J1"].has_catalog_magnitude is False


def test_catalog_magnitude_rule() -> None:
    """The rule rejects missing, zero, instrumental and non-number values."""
    assert has_catalog_magnitude(6.5)
    assert has_catalog_magnitude(-1.4)
    for value in (None, "", 0, 0.0, -12.0, float("nan"), True):
        assert not has_catalog_magnitude(value)
    assert StellarObject(id="x", magnitude=7.0).model_dump(by_alias=True)["hasCatalogMagnitude"] is True


def test_useful_order_puts_spectra_names_photometry_then_brightness_first(catalog: StellarCatalog) -> None:
    """Spectra first, then named stars, then photometry, then brightest."""
    ids = _ids(catalog.query(target=M13, order_by="useful"))

    assert ids == ["HD 1", "HD 3", "HD 2", "FIELD_J1"]


def test_match_order_ranks_by_spectrum_match(catalog: StellarCatalog) -> None:
    """The best-matched star comes first; each star carries its difference."""
    stars = list(catalog.query(spectral_class="G", order_by="match"))

    assert [star.id for star in stars] == ["HD 3", "HD 1"]
    assert [star.spectroscopy.self_determined_spectral_type_rms for star in stars] == [0.02, 0.04]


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


def test_overlay_places_stars_through_the_image_wcs(catalog: StellarCatalog, tmp_path: Path) -> None:
    """Stars inside the image get pixel positions, most useful first."""
    image = tmp_path / "m13_stack.fits"
    _write_reference_image(image)
    target = Target(
        id="M 13",
        stacks=[StackConfigurationResult(configuration_key="Camera A@300mm", stacked_image=str(image))],
    )
    catalog._catalog_access.put([target], "target_catalog", {})

    overlay = _overlay(catalog, "M_13", limit=10).stars

    assert [star.id for star in overlay] == ["HD 3"]
    placed = overlay[0]
    assert placed.x == pytest.approx(100.0, abs=0.2)
    assert placed.y == pytest.approx(50.0, abs=0.2)
    assert placed.model_dump(by_alias=True)["referenceWidth"] == 200
    assert placed.reference_height == 100


def test_overlay_uses_saved_centers_when_the_image_has_no_wcs(tmp_path: Path) -> None:
    """Without a WCS, stars use the pixel center saved at detection."""
    catalog = _catalog(tmp_path)
    centered = StellarObject(
        id="HD 5", name="Delta", target_ids=["M 13"], magnitude=7.0, is_catalog_identified=True, radius_px=3.5
    )
    centered.star_data = {"xcentroid": 12.25, "ycentroid": 40.0}
    catalog._catalog_access.put(
        [centered, StellarObject(id="HD 6", name="Unplaced", target_ids=["M 13"], magnitude=6.0)],
        "stellar_catalog",
        {},
    )

    overlay = _overlay(catalog, "M 13").stars

    assert [(star.id, star.x, star.y, star.radius_px) for star in overlay] == [("HD 5", 13.2, 41.0, 3.5)]
    assert overlay[0].is_catalog_identified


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


def _put_centered_star(catalog: StellarCatalog) -> None:
    """Save one M 13 star that has a saved pixel center and no sky position."""
    centered = StellarObject(
        id="HD 5", name="Delta", target_ids=["M 13"], magnitude=7.0, is_catalog_identified=True
    )
    centered.star_data = {"xcentroid": 12.25, "ycentroid": 40.0}
    catalog._catalog_access.put([centered], "stellar_catalog", {})


def _two_stack_target(stack_path: Path, other_path: Path) -> Target:
    """Build an M 13 target with two stacks, the first one current.

    Returns
    -------
    target : `Target`
        A target with a stack for each of two camera setups.
    """
    return Target(
        id="M 13",
        stacks=[
            StackConfigurationResult(configuration_key="Camera A@300mm", stacked_image=str(stack_path)),
            StackConfigurationResult(configuration_key="Camera B@400mm", stacked_image=str(other_path)),
        ],
    )


def test_overlay_follows_the_named_image_not_the_current_stack(
    catalog: StellarCatalog, tmp_path: Path
) -> None:
    """A named image with a WCS places the stars through that WCS and size."""
    current_stack = tmp_path / "current_stack.fits"
    _write_plain_image(current_stack, 300, 150)
    shown = tmp_path / "shown_stack.fits"
    _write_reference_image(shown)
    catalog._catalog_access.put([_two_stack_target(current_stack, shown)], "target_catalog", {})

    overlay = _overlay(catalog, "M 13", image_path=str(shown)).stars

    assert [star.id for star in overlay] == ["HD 3"]
    assert overlay[0].x == pytest.approx(100.0, abs=0.2)
    assert (overlay[0].reference_width, overlay[0].reference_height) == (200, 100)


def test_overlay_ignores_saved_centers_from_another_stack(tmp_path: Path) -> None:
    """Two stacks and no WCS: saved centers are not used; a reason shows."""
    catalog = _catalog(tmp_path)
    _put_centered_star(catalog)
    current_stack = tmp_path / "current_stack.fits"
    _write_plain_image(current_stack, 300, 150)
    other = tmp_path / "other_stack.fits"
    _write_plain_image(other, 600, 400)
    catalog._catalog_access.put([_two_stack_target(current_stack, other)], "target_catalog", {})

    answer = _overlay(catalog, "M 13", image_path=str(current_stack))

    assert answer.stars == ()
    assert answer.reason == "No sky solution for this image yet"


def test_overlay_does_not_draw_on_a_header_that_is_only_a_pointing_guess(tmp_path: Path) -> None:
    """A sky map with no plate-solve mark places no stars and says why."""
    catalog = _catalog(tmp_path)
    _put_centered_star(catalog)
    guess = tmp_path / "guess_stack.fits"
    _write_reference_image(guess, plate_solved=False)
    other = tmp_path / "other_stack.fits"
    _write_plain_image(other, 600, 400)
    catalog._catalog_access.put([_two_stack_target(other, guess)], "target_catalog", {})

    answer = _overlay(catalog, "M 13", image_path=str(guess))

    assert answer.stars == ()
    assert answer.reason == "Header pointing only, not plate-solved"


def test_overlay_reads_fit_and_fts_files_in_any_case(catalog: StellarCatalog, tmp_path: Path) -> None:
    """The file ending may be .fit, .FTS or .fits."""
    for name in ("shown.fit", "shown2.FTS", "shown3.FITS"):
        shown = tmp_path / name
        _write_reference_image(shown)
        current = tmp_path / f"current_{name}"
        _write_plain_image(current, 300, 150)
        catalog._catalog_access.put([_two_stack_target(current, shown)], "target_catalog", {})

        overlay = _overlay(catalog, "M 13", image_path=str(shown)).stars

        assert [star.id for star in overlay] == ["HD 3"], name


def test_overlay_uses_saved_centers_for_the_only_stack(tmp_path: Path) -> None:
    """With one stack and no WCS, saved centers belong to that stack."""
    catalog = _catalog(tmp_path)
    _put_centered_star(catalog)
    stack = tmp_path / "only_stack.fits"
    _write_plain_image(stack, 300, 150)
    target = Target(
        id="M 13",
        stacks=[StackConfigurationResult(configuration_key="Camera A@300mm", stacked_image=str(stack))],
    )
    catalog._catalog_access.put([target], "target_catalog", {})

    answer = _overlay(catalog, "M 13", image_path=str(stack))

    assert [(star.id, star.x, star.y) for star in answer.stars] == [("HD 5", 13.2, 41.0)]
    assert answer.reason is None


def test_catalog_magnitude_filter_in_a_region(catalog: StellarCatalog) -> None:
    """A region search can keep only stars with a real catalog magnitude."""
    ids = _ids(catalog.query(ra_deg=250.42, dec_deg=36.45, radius_deg=0.5, has_catalog_magnitude=True))
    others = _ids(catalog.query(ra_deg=250.42, dec_deg=36.45, radius_deg=0.5, has_catalog_magnitude=False))

    assert ids == ["HD 1", "HD 2"]
    assert others == ["FIELD_J1", "HD 3"]


def test_overlay_never_labels_clusters_or_field_detections(tmp_path: Path) -> None:
    """Cluster entries, single-frame detections and Star_ ids get no label."""
    catalog = _catalog(tmp_path)
    centers = {"xcentroid": 50.0, "ycentroid": 60.0}
    catalog._catalog_access.put(
        [
            StellarObject(
                id="M_13_Cluster", target_ids=["M 13"], stellar_spectral_type="Cluster", star_data=centers
            ),
            StellarObject(id="M 13:2026-01-14:0:0:Star_42", target_ids=["M 13"], star_data=centers),
            StellarObject(id="Star_99", target_ids=["M 13"], star_data=centers),
            StellarObject(id="FIELD_J249.7726+35.4880", target_ids=["M 13"], star_data=centers),
        ],
        "stellar_catalog",
        {},
    )

    overlay = _overlay(catalog, "M 13").stars

    assert [star.id for star in overlay] == ["FIELD_J249.7726+35.4880"]


def test_overlay_puts_catalog_identified_stars_first_and_respects_the_limit(tmp_path: Path) -> None:
    """A catalog-identified star outranks brighter-numbered field stars."""
    catalog = _catalog(tmp_path)
    field_stars = [
        StellarObject(
            id=f"FIELD_J{n}",
            target_ids=["M 13"],
            magnitude=10.0 + n,
            star_data={"xcentroid": n, "ycentroid": n},
        )
        for n in range(10)
    ]
    identified = StellarObject(
        id="TYC 1234",
        name="HD 149757",
        target_ids=["M 13"],
        stellar_spectral_type="O9.5V",
        is_catalog_identified=True,
        magnitude=2.56,
        star_data={"xcentroid": 800.0, "ycentroid": 600.0},
    )
    catalog._catalog_access.put([*field_stars, identified], "stellar_catalog", {})

    overlay = _overlay(catalog, "M 13", limit=3).stars

    assert [star.id for star in overlay] == ["TYC 1234", "FIELD_J0", "FIELD_J1"]
    assert overlay[0].spectral_type == "O9.5V"
    assert overlay[0].model_dump(by_alias=True)["isCatalogIdentified"] is True
