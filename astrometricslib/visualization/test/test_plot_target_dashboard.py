"""Purpose: Unit tests for plot_target_dashboard and helpers.

Description: Verifies standalone stellar plotting, target plotting,
error checking, and layout generation. The target charts read their stars
from the catalog storage through the star query owner; here a stand-in
storage answers that query with its own ``query`` return value.
"""

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import astropy.units as u
import matplotlib.pyplot as plt
import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.io import fits

from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.models.catalog_values import _SIMBAD_EPOCH, CatalogValues, _catalog_sky
from astrometricslib.models.moving_object import AsteroidDetectionCandidate, CascadeStage, FrameDetection
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.stellar_spectrum import (
    SpectrumClassification,
    SpectrumExtraction,
    build_stellar_spectrum,
)
from astrometricslib.models.target import Stack, _detection_table
from astrometricslib.visualization.helpers import (
    plot_astrometry,
    plot_stellar_analyses,
    plot_stellar_analysis,
    plot_stellar_photometry,
    plot_stellar_spectroscopy,
    plot_target_dashboard,
    plot_target_photometry,
    plot_target_spectroscopy,
)

FRAMES = ["/f/1.fits", "/f/2.fits", "/f/3.fits"]
"""The frames of the test light curves."""


@pytest.fixture(autouse=True)
def stars_from_the_stand_in_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    """Answer the star query owners from the stand-in storage's ``query``.

    Parameters
    ----------
    monkeypatch : `pytest.MonkeyPatch`
        Replaces the owners for the test.
    """
    from astrometricslib.pipelines.shared import star_catalog_queries

    def summaries(storage: Any, **_: Any) -> Any:
        """Give the stars the stand-in storage holds, as a page.

        Returns
        -------
        page : `types.SimpleNamespace`
            Its ``items`` are the stand-in's ``query`` return value.
        """
        return SimpleNamespace(items=list(storage.query()))

    def read(storage: Any, star_ids: list[str]) -> list:
        """Give the stand-in's stars that have the ids.

        Returns
        -------
        stars : `list`
            The stars found.
        """
        wanted = set(star_ids)
        return [star for star in storage.query() if star.id in wanted]

    monkeypatch.setattr(star_catalog_queries, "query_star_summaries", summaries)
    monkeypatch.setattr(star_catalog_queries, "read_stars", read)


def _spectrum(
    spectral_type: str = "G2V",
    angle: float | None = None,
    rectangle: list[float] | None = None,
    position: list[float] | None = None,
) -> Any:
    """Build a three-point spectrum of our own.

    Parameters
    ----------
    spectral_type : `str`, optional
        The type our classifier gave.
    angle : `float`, optional
        The dispersion angle in degrees.
    rectangle : `list` [`float`], optional
        The extraction box ``[x, y, width, height]``.
    position : `list` [`float`], optional
        The zero-order star position in the spectral image.

    Returns
    -------
    spectrum : `StellarSpectrum`
        The record.
    """
    return build_stellar_spectrum(
        np.array([4000.0, 5000.0, 6000.0]),
        np.array([10.0, 25.0, 15.0]),
        np.array([1.0, 1.0, 1.0]),
        target_id="M 13",
        configuration_id="setup-1",
        filter="Star Analyzer 200",
        job_id="job-1",
        classification=SpectrumClassification(spectral_type=spectral_type),
        extraction=SpectrumExtraction(
            dispersion_angle_deg=angle, rectangle=rectangle, star_position_px=position
        ),
    )


def _star(
    star_id: str,
    target_id: str = "M 13",
    *,
    magnitude: float | None = None,
    light_curve: Any = None,
    spectra: list[Any] | None = None,
) -> StellarObject:
    """Build a star of a target.

    Parameters
    ----------
    star_id : `str`
        The star's id, also its name.
    target_id : `str`, optional
        The target the star belongs to.
    magnitude : `float`, optional
        The catalog magnitude.
    light_curve : `astropy.timeseries.TimeSeries`, optional
        The light curve.
    spectra : `list`, optional
        The spectra.

    Returns
    -------
    star : `StellarObject`
        The star.
    """
    fields: dict[str, Any] = {
        "id": star_id,
        "name": star_id,
        "target_ids": [target_id],
        "sky": SkyCoord(150.0 * u.deg, 30.0 * u.deg),
        "spectra": spectra or [],
    }
    if light_curve is not None:
        fields["light_curve"] = light_curve
    if magnitude is not None:
        fields["catalog"] = CatalogValues(
            source="SIMBAD",
            job_id="job-1",
            sky=_catalog_sky(150.0, 30.0, _SIMBAD_EPOCH),
            mag=magnitude,
            band="V",
        )
    return StellarObject(**fields)


def _stack(path: str, centers: dict[str, tuple[float, float]] | None = None, **fields: str) -> Any:
    """Build a stack record with the stars its star finder detected.

    Parameters
    ----------
    path : `str`
        The stacked image file.
    centers : `dict` [`str`, `tuple` [`float`, `float`]], optional
        The pixel center of each detected star, by star id.
    **fields
        Other stack fields, such as ``filter``.

    Returns
    -------
    stack : `Stack`
        The stack.
    """
    stack = Stack(configuration_id="main", stacked_image=path, **fields)
    ids = list(centers or {})
    stack._detections = _detection_table(
        ids,
        [centers[i][0] for i in ids],
        [centers[i][1] for i in ids],
        [1000.0] * len(ids),
        [3.0] * len(ids),
    )
    return stack


def _storage(*stars: StellarObject) -> MagicMock:
    """Build a stand-in storage that holds some stars.

    Returns
    -------
    storage : `unittest.mock.MagicMock`
        Answers ``query`` with the stars and ``read_star_radii`` with none.
    """
    storage = MagicMock()
    storage.query.return_value = list(stars)
    storage.read_star_radii.return_value = {}
    return storage


def test_plot_stellar_photometry_renders_light_curve(make_light_curve: Callable[..., Any]) -> None:
    """Verify plot_stellar_photometry returns a figure.

    Tests basic photometry rendering when light curve data is present.
    """
    star = _star("Test Star Photometry", light_curve=make_light_curve(FRAMES))

    fig = plot_stellar_photometry(star)
    assert isinstance(fig, plt.Figure)
    plt.close(fig)


def test_plot_stellar_photometry_raises_on_missing_light_curve() -> None:
    """Verify plot_stellar_photometry raises InvalidArgumentError.

    Tests error handling for missing photometry data.
    """
    with pytest.raises(InvalidArgumentError, match="no photometry attribute"):
        plot_stellar_photometry(StellarObject(id="Bare"))


def test_plot_stellar_spectroscopy_renders_spectrum() -> None:
    """Verify plot_stellar_spectroscopy returns a figure.

    Tests basic spectroscopy rendering when spectrum data is present.
    """
    star = _star("Test Star Spectrum", spectra=[_spectrum()])

    fig = plot_stellar_spectroscopy(star)
    assert isinstance(fig, plt.Figure)
    plt.close(fig)


def test_plot_stellar_spectroscopy_raises_on_missing_spectrum() -> None:
    """Verify plot_stellar_spectroscopy raises InvalidArgumentError.

    Tests error handling for missing spectrum data.
    """
    with pytest.raises(InvalidArgumentError, match="no processed spectrum data"):
        plot_stellar_spectroscopy(StellarObject(id="Bare"))


def test_plot_target_dashboard_raises_on_missing_stacked_image() -> None:
    """Verify plot_target_dashboard raises InvalidArgumentError.

    Tests target validation when stacked image is missing.
    """
    mock_target = MagicMock()
    mock_target.id = "M 13"
    mock_target.stacks = []
    mock_astrometrics = MagicMock()

    with pytest.raises(InvalidArgumentError, match="has no stacked image"):
        plot_target_dashboard(mock_target, mock_astrometrics.stars)


def test_plot_target_dashboard_raises_on_no_catalog_stars() -> None:
    """Verify plot_target_dashboard raises InvalidArgumentError.

    Tests star list validation when the stack detected none of the stars.
    """
    mock_target = MagicMock()
    mock_target.id = "M 13"
    mock_target.stacks = [_stack("/fake/path/stacked.fits")]
    synthetic = _star("Star_1")

    with pytest.raises(InvalidArgumentError, match="No detected stars found"):
        plot_target_dashboard(mock_target, _storage(synthetic))


def test_plot_target_dashboard_dynamic_layout_cases(
    monkeypatch: pytest.MonkeyPatch, make_light_curve: Callable[..., Any]
) -> None:
    """Verify dynamic figure layout generation.

    Tests 3-panel, 2-panel, and 1-panel dynamic layout cases.
    """
    mock_target = MagicMock()
    mock_target.id = "M 13"

    # Mock AstrometricsImage so no disk read occurs
    mock_img_instance = MagicMock()
    mock_img_instance.data = [[1, 2], [3, 4]]
    monkeypatch.setattr(
        "astrometricslib.visualization.helpers.AstrometricsImage",
        lambda p: mock_img_instance,
    )

    # 1. One star holding both a light curve and a spectrum with a box
    mock_target.stacks = [_stack("/fake/path/stacked.fits", {"Gaia DR3 12345": (100.0, 100.0)})]
    both = _star(
        "Gaia DR3 12345",
        magnitude=10.5,
        light_curve=make_light_curve(FRAMES),
        spectra=[_spectrum(angle=45.0)],
    )
    fig_both = plot_target_dashboard(mock_target, _storage(both))
    assert len(fig_both.axes) == 3
    plt.close(fig_both)

    # Photometry only -> 2 axes
    mock_target.stacks = [_stack("/fake/path/stacked.fits", {"Gaia DR3 99999": (50.0, 50.0)})]
    photometry_only = _star("Gaia DR3 99999", magnitude=11.0, light_curve=make_light_curve(FRAMES))
    fig_photo_only = plot_target_dashboard(mock_target, _storage(photometry_only))
    assert len(fig_photo_only.axes) == 2
    plt.close(fig_photo_only)

    # Neither (star field only) -> 1 axis
    mock_target.stacks = [_stack("/fake/path/stacked.fits", {"Gaia DR3 88888": (20.0, 20.0)})]
    bare = _star("Gaia DR3 88888", magnitude=12.0)
    fig_bare = plot_target_dashboard(mock_target, _storage(bare))
    assert len(fig_bare.axes) == 1
    plt.close(fig_bare)


def test_plot_stellar_analysis_renders_both_panels(make_light_curve: Callable[..., Any]) -> None:
    """Verify plot_stellar_analysis renders both photometry and spectroscopy.

    Tests 2-panel figure generation when both data types are available.
    """
    star = _star(
        "Combined Star",
        light_curve=make_light_curve(FRAMES[:2]),
        spectra=[_spectrum("K0V")],
    )

    fig = plot_stellar_analysis(star)
    assert isinstance(fig, plt.Figure)
    assert len(fig.axes) == 2
    plt.close(fig)

    # Alias check
    fig_alias = plot_stellar_analyses(star)
    assert isinstance(fig_alias, plt.Figure)
    plt.close(fig_alias)


def test_plot_stellar_analysis_raises_on_empty_star() -> None:
    """Verify plot_stellar_analysis raises InvalidArgumentError on empty star.

    Tests error handling when neither photometry nor spectroscopy is present.
    """
    with pytest.raises(InvalidArgumentError, match="neither photometry nor spectrum"):
        plot_stellar_analysis(StellarObject(id="Bare"))


def test_plot_target_spectroscopy_renders_raw_and_calibrated_panels_side_by_side() -> None:
    """Verify plot_target_spectroscopy draws three panels, not a toggle.

    The image panel, plus a raw-counts panel and a separate calibrated
    (response-corrected) panel, both visible at once.
    """
    stack = Stack(
        target_id="Navi", filter="Star Analyzer 200", stacked_image="/fake/path/spectral_stack.fits"
    )

    mock_img_instance = MagicMock()
    mock_img_instance.data = [[1, 2], [3, 4]]

    star = _star(
        "* gam Cas",
        "Navi",
        magnitude=2.5,
        spectra=[
            _spectrum("B0.5IVpe", angle=0.0, rectangle=[100.0, 100.0, 20.0, 60.0], position=[100.0, 100.0])
        ],
    )

    with patch("astrometricslib.visualization.helpers.AstrometricsImage", return_value=mock_img_instance):
        fig = plot_target_spectroscopy(stack, _storage(star))

    # Image + raw spectrum + calibrated spectrum.
    assert len(fig.axes) == 3
    raw_axis, calibrated_axis = fig.axes[1], fig.axes[2]
    assert "Raw" in raw_axis.get_title()
    assert raw_axis.get_ylabel() == "Raw Counts"
    assert "Calibrated" in calibrated_axis.get_title()
    assert calibrated_axis.get_ylabel() == "Normalized Flux"
    plt.close(fig)


def _spectral_only_star() -> StellarObject:
    """Build a star with an extracted spectrum and an extraction box.

    Returns
    -------
    star : `StellarObject`
        A star of target "Alcor" that has no detection on an imaging stack.
    """
    return _star(
        "* 80 UMa",
        "Alcor",
        magnitude=4.0,
        spectra=[_spectrum("A5V", angle=0.0, rectangle=[16.0, 16.0, 8.0, 20.0], position=[16.0, 16.0])],
    )


def test_plot_target_spectroscopy_needs_only_the_spectral_stack(tmp_path: Path) -> None:
    """Verify a spectral stack is drawn with no imaging stack.

    Uses a small real FITS file.
    """
    spectral_path = tmp_path / "spectral_stack.fits"
    fits.PrimaryHDU(np.random.default_rng(0).random((32, 32)).astype(np.float32)).writeto(spectral_path)
    stack = Stack(target_id="Alcor", filter="Star Analyzer 200", stacked_image=str(spectral_path))

    fig = plot_target_spectroscopy(stack, _storage(_spectral_only_star()))

    assert len(fig.axes) == 3
    plt.close(fig)


def test_plot_target_spectroscopy_without_spectra_raises_a_clear_error() -> None:
    """Verify a stack whose target has no spectrum is refused."""
    stack = Stack(target_id="Alcor", filter="Star Analyzer 200", stacked_image="/fake/spec.fits")
    with pytest.raises(InvalidArgumentError, match="No extracted spectra"):
        plot_target_spectroscopy(stack, _storage())


def test_the_stack_charts_draw_the_stack_given(make_light_curve: Callable[..., Any]) -> None:
    """The image and the star places come from that stack, not the newest."""
    star = _star("Gaia DR3 12345", "M 13", magnitude=5.0, light_curve=make_light_curve(FRAMES))
    stack = _stack("/fake/older.fits", {"Gaia DR3 12345": (100.0, 100.0)})
    stack.target_id = "M 13"
    image = MagicMock()
    image.data = [[1, 2], [3, 4]]

    with patch("astrometricslib.visualization.helpers.AstrometricsImage", return_value=image) as opened:
        for chart in (plot_astrometry, plot_target_photometry):
            plt.close(chart(stack, _storage(star)))

    assert [call.args for call in opened.call_args_list] == [("/fake/older.fits",)] * 2


def test_plot_target_dashboard_draws_asteroid_candidates_on_the_star_field(tmp_path: Path) -> None:
    """Verify a target's asteroid candidates are drawn on the astrometry panel.

    Uses a real stacked-image FITS file (with a real WCS) rather than
    the monkeypatched `AstrometricsImage` the layout-cases test uses,
    since drawing a candidate's track requires projecting its RA/Dec
    through that WCS.
    """
    stack_path = tmp_path / "stack.fits"
    header = fits.Header()
    header["CTYPE1"] = "RA---TAN"
    header["CTYPE2"] = "DEC--TAN"
    header["CRVAL1"] = 150.0
    header["CRVAL2"] = 30.0
    header["CRPIX1"] = 32.0
    header["CRPIX2"] = 32.0
    header["CD1_1"] = -0.0005
    header["CD1_2"] = 0.0
    header["CD2_1"] = 0.0
    header["CD2_2"] = 0.0005
    header["CUNIT1"] = "deg"
    header["CUNIT2"] = "deg"
    fits.PrimaryHDU(np.zeros((64, 64), dtype=np.float32), header=header).writeto(stack_path, overwrite=True)

    candidate = AsteroidDetectionCandidate(
        id="candidate-1",
        target_id="M 13",
        frame_detections=[
            FrameDetection(
                frame_path="/fake/frame0.fits",
                timestamp=0.0,
                pixel_x=5.0,
                pixel_y=5.0,
                right_ascension_deg=150.0,
                declination_deg=30.0,
            ),
        ],
        cascade_stage=CascadeStage.RATE_LINEARITY_CONFIRMED,
    )

    mock_target = MagicMock()
    mock_target.id = "M 13"
    mock_target.stacks = [_stack(str(stack_path), {"Gaia DR3 88888": (20.0, 20.0)})]
    mock_target.stacks[0].asteroids = [candidate]
    bare = _star("Gaia DR3 88888", magnitude=12.0)

    fig = plot_target_dashboard(mock_target, _storage(bare))

    (ax_astrometry,) = fig.axes
    assert len(ax_astrometry.lines) == 1
    plt.close(fig)
