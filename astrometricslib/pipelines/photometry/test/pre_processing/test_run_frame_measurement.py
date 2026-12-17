"""Tests of the frame-wide centroid check in `run_frame_measurement`.

A frame whose stars each appear twice (a jolt during the exposure) puts every
star's own centroid between its two images, about the same distance from the
sky map's position. Re-centering then gives some stars one aperture and the
rest another. The check must keep such a frame at the sky map's positions and
leave an ordinary frame alone.
"""

from pathlib import Path
from types import SimpleNamespace

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS

from astrometricslib.foundation.observatory_site import ObservatorySite
from astrometricslib.pipelines.photometry.pre_processing.batch_aperture_photometry import (
    FrameBatchMeasurement,
    measure_frame_batch,
)
from astrometricslib.pipelines.photometry.pre_processing.detector_noise import DetectorNoise
from astrometricslib.pipelines.photometry.pre_processing.run_frame_measurement import (
    FrameJob,
    SessionMeasurementSetup,
    frame_centroids_are_biased,
    measure_frame,
)
from astrometricslib.pipelines.shared.airmass import computed_airmass

SATURATION_ADU = 60000.0
SKY_ADU = 800.0
STAR_SIGMA_PX = 1.5
STAR_COLUMNS = np.arange(30.0, 270.0, 30.0)
STAR_ROWS = np.arange(30.0, 270.0, 30.0)


def build_frame(second_image_offset_px: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Make a frame of bright stars, each with an optional second image.

    Parameters
    ----------
    second_image_offset_px : `float`
        How far the second image lies from the first, along both axes. Zero
        gives single stars.

    Returns
    -------
    data, x, y : `numpy.ndarray`
        The frame, and the first image's column and row of each star (the
        sky map's position).
    """
    columns, rows = np.meshgrid(STAR_COLUMNS, STAR_ROWS)
    columns, rows = columns.ravel(), rows.ravel()
    row_grid, column_grid = np.mgrid[0:300, 0:300]
    data = np.full((300, 300), SKY_ADU)
    for column, row in zip(columns, rows, strict=True):
        images = [(column, row, 16000.0)]
        if second_image_offset_px:
            images.append((column - second_image_offset_px, row - second_image_offset_px, 12000.0))
        for image_column, image_row, peak in images:
            data += peak * np.exp(
                -((column_grid - image_column) ** 2 + (row_grid - image_row) ** 2) / (2 * STAR_SIGMA_PX**2)
            )
    return np.random.default_rng(3).normal(data, 5.0), columns + 0.1, rows - 0.1


def measure(data: np.ndarray, x: np.ndarray, y: np.ndarray) -> FrameBatchMeasurement:
    """Measure every star with re-centering on.

    Parameters
    ----------
    data : `numpy.ndarray`
        The frame.
    x, y : `numpy.ndarray`
        The sky map's positions.

    Returns
    -------
    batch : `FrameBatchMeasurement`
        The batch measurement.
    """
    return measure_frame_batch(
        data, x, y, np.ones(len(x), dtype=bool), saturation_threshold_adu=SATURATION_ADU
    )


def test_ordinary_frame_is_not_biased() -> None:
    """Single stars re-center within a fraction of a pixel."""
    data, x, y = build_frame(0.0)
    batch = measure(data, x, y)
    assert batch.centroid_refined.all()
    assert not frame_centroids_are_biased(batch, x, y)


def test_double_image_frame_is_biased() -> None:
    """Stars seen twice pull every centroid about 1 px off the map."""
    data, x, y = build_frame(2.0)
    batch = measure(data, x, y)
    assert batch.centroid_refined.any()
    assert frame_centroids_are_biased(batch, x, y)


def test_frame_with_no_recentered_star_is_not_biased() -> None:
    """A frame with nothing re-centered has no centroid to doubt."""
    data, x, y = build_frame(2.0)
    batch = measure_frame_batch(
        data, x, y, np.zeros(len(x), dtype=bool), saturation_threshold_adu=SATURATION_ADU
    )
    assert not frame_centroids_are_biased(batch, x, y)


def test_frame_without_site_cards_gets_airmass_computed_from_the_configured_site(tmp_path: Path) -> None:
    """A frame with no site cards and no airmass card gets a computed airmass.

    The same frame measured with no configured site has no airmass (NaN), so
    the value can only have come from the setup's site.
    """
    data, x, y = build_frame(0.0)
    header = fits.Header()
    header["DATE-OBS"] = "2026-03-15T04:00:00"
    header["EXPTIME"] = 10.0
    header["RA"] = 150.0
    header["DEC"] = 45.0
    path = tmp_path / "frame.fits"
    fits.PrimaryHDU(data.astype(np.float32), header=header).writeto(path)

    # A sky map with one pixel per arcsecond, so every star has a sky position.
    sky_map = WCS(naxis=2)
    sky_map.wcs.crpix = [150.0, 150.0]
    sky_map.wcs.crval = [150.0, 45.0]
    sky_map.wcs.cdelt = [-1.0 / 3600.0, 1.0 / 3600.0]
    sky_map.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    sky = sky_map.all_pix2world(np.column_stack([x, y]), 0)
    mapping = SimpleNamespace(frame_wcs=sky_map)

    site = ObservatorySite(latitude_deg=45.68, longitude_deg=-111.04, elevation_m=1500.0)
    expected = computed_airmass(header, site)
    assert expected is not None

    def airmass_with(configured_site: ObservatorySite | None) -> float:
        """Measure the frame with the given site and return its airmass.

        Parameters
        ----------
        configured_site : `ObservatorySite` or `None`
            The site the setup carries.

        Returns
        -------
        airmass : `float`
            The measurement's airmass, NaN when none was found.
        """
        setup = SessionMeasurementSetup(
            right_ascension_deg=sky[:, 0],
            declination_deg=sky[:, 1],
            refine_centroid=np.zeros(len(x), dtype=bool),
            reference_neighbors=None,
            saturation_threshold_adu=SATURATION_ADU,
            noise=DetectorNoise(),
            observatory_site=configured_site,
        )
        outcome = measure_frame(FrameJob(str(path), 0, 1, mapping), setup)  # type: ignore[arg-type]
        assert outcome["status"] == "success", outcome
        return float(outcome["measurement"].airmass)

    assert abs(airmass_with(site) - expected) < 1e-6
    assert np.isnan(airmass_with(None))
