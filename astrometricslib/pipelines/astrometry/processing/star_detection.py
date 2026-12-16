"""Finds the unique stars in an image and estimates how faint they reach.

`StarIdentifier.detect_stars` uses `find_unique_stars`: it runs the source
detector, bins a color (Bayer) frame first so the detector sees whole stars,
looks again at a wider kernel for bright wide sources, removes duplicate
detections and drops the extended ones (galaxy cores and knots) with the
point-source test (`point_source_test`). `estimate_faintest_detected_magnitude`
reads how faint the detected stars go from their catalog magnitudes, so the
Gaia query depth can be checked against it.
"""

import logging
import math
from collections.abc import Sequence

import numpy as np
from astropy.nddata import block_reduce

from astrometricslib.foundation.parameters import resolve
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    TunedParameter,
)
from astrometricslib.pipelines.astrometry.pre_processing.fwhm import measure_blob_width_from_data
from astrometricslib.pipelines.astrometry.pre_processing.source_detection import SourceDetector
from astrometricslib.pipelines.astrometry.processing.point_source_test import (
    POINT_SOURCE_DROP_PROBABILITY,
    STATUS_DROPPED,
    PointSourceReport,
    measure_star_width,
    score_point_sources,
)
from astrometricslib.pipelines.photometry.processing.catalog_zero_point import CatalogBand, catalog_band_of
from astrometricslib.pipelines.shared.quality.saturation import find_saturation_plateau_ceiling
from astrometricslib.utilities.exceptions import DATA_ERRORS
from astrometricslib.utilities.table_cells import optional_float

logger = logging.getLogger(__name__)


# --- Preparing the Image for Star Detection ---------------------------------
#
# The star-finding algorithm assumes background noise is random for
# every pixel. Color images break this rule because the debayering
# process interpolates colors, linking neighboring pixels together.
# This tricks the algorithm into thinking the noise clumps are
# actually stars. Tests showed this causes thousands of false
# detections and makes it nearly impossible to match real stars to
# the catalog.
#
# To fix this, shrink the image to half its size (2x2 averaging)
# before looking for stars. Tests prove this successfully breaks up
# the noise clumps without missing any real stars, dropping false
# detections significantly.
COLOR_DETECTION_BIN_FACTOR = TunedParameter(
    name="astrometry.color_detection_bin_factor",
    default=2,
    unit="px per bin side",
    description="How many pixels per side are averaged into one before stars are found in a color frame.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.EQUIPMENT_PROFILE,
    equipment=frozenset({EquipmentKind.CAMERA}),
    register_entry="AST-D03",
)


# The faint end of a frame's detections, as a percentile of their fluxes. On
# the NGC 7331 stack (2026-11-20) the single faintest detection read G 20.2
# and flagged the depth as exceeded, while 99 percent of the Gaia-matched
# stars were brighter than G 19.6. Structure of the check, not a tuned value.
FAINT_END_PERCENTILE = 1.0


MINIMUM_STARS_FOR_DEPTH_ESTIMATE = TunedParameter(
    name="astrometry.minimum_stars_for_depth_estimate",
    default=5,
    unit="stars",
    description="Fewest catalog-identified stars needed to estimate the Gaia search depth from the frame.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.STATISTICS,
    register_entry="AST-D11",
)


def _block_average(data: np.ndarray, factor: int) -> np.ndarray:
    """Shrink an image by averaging groups of pixels together.

    Parameters
    ----------
    data : `numpy.ndarray`
        The image data.
    factor : `int`
        How many pixels to group together (e.g., 2 means 2x2 blocks).

    Returns
    -------
    binned : `numpy.ndarray`
        The shrunk image.
    """
    return block_reduce(data, factor, func=np.mean)


def _rescale_source_centroids(sources: list[dict], factor: int) -> None:
    """Convert star locations found in a shrunk image back to normal size.

    Parameters
    ----------
    sources : `list` [`dict`]
        The list of stars found.
    factor : `int`
        The same shrink factor used in `_block_average`.
    """
    offset = (factor - 1) / 2.0
    for source in sources:
        for x_key, y_key in (("x_centroid", "y_centroid"), ("xcentroid", "ycentroid")):
            if x_key in source and source[x_key] is not None:
                source[x_key] = source[x_key] * factor + offset
            if y_key in source and source[y_key] is not None:
                source[y_key] = source[y_key] * factor + offset
        if source.get("radius_px") is not None:
            source["radius_px"] = source["radius_px"] * factor


def estimate_faintest_detected_magnitude(
    stellar_objects: list[StellarObject], fluxes: Sequence[float | None]
) -> float | None:
    """Estimate the Gaia G magnitude of the faintest detected star of a frame.

    The detected stars that Gaia identified have both a measured flux and a
    Gaia G magnitude. Magnitude is ``zero_point - 2.5 * log10(flux)``, so
    each such star gives a G zero point, and the median is the frame's. Stars
    SIMBAD named carry a V magnitude and are left out (see
    `catalog_zero_point.catalog_band_of`), so the answer is in the G band the
    query depth is set in. The faint end is the flux that 99 percent of the
    detections exceed (`FAINT_END_PERCENTILE`), not the single faintest one,
    because the very faintest detections are mostly noise peaks. It is only
    a check of the predicted query depth (see `gaia_depth.depth_exceeded`);
    it does not set the depth.

    Parameters
    ----------
    stellar_objects : `list` [`StellarObject`]
        Every detected star of the frame, after the catalog matching.
    fluxes : `~collections.abc.Sequence` [`float` or `None`]
        The star finder's flux of each star, in the order of
        ``stellar_objects`` (the star holds no flux of its own; the stack's
        ``detections`` table does). `None` for a star with no flux.

    Returns
    -------
    magnitude : `float` or `None`
        The estimate, or `None` when fewer than
        `MINIMUM_STARS_FOR_DEPTH_ESTIMATE` stars have both a positive flux
        and a Gaia G magnitude.
    """
    detected_fluxes: list[float] = []
    zero_points: list[float] = []
    for star, raw_flux in zip(stellar_objects, fluxes, strict=True):
        flux = optional_float(raw_flux)
        if flux is None or flux <= 0:
            continue
        detected_fluxes.append(flux)
        # Only Gaia G magnitudes give a G zero point: a SIMBAD match carries a
        # V magnitude, which differs from G by the star's color.
        catalog = star.catalog
        magnitude = None if catalog is None else optional_float(catalog.mag)
        if magnitude is not None and catalog_band_of(catalog.band) is CatalogBand.GAIA_G:
            zero_points.append(magnitude + 2.5 * math.log10(flux))
    if len(zero_points) < resolve(MINIMUM_STARS_FOR_DEPTH_ESTIMATE).value:
        return None
    faint_flux = float(np.percentile(detected_fluxes, FAINT_END_PERCENTILE, method="lower"))
    return float(np.median(zero_points)) - 2.5 * math.log10(faint_flux)


def find_unique_stars(
    detector: SourceDetector,
    data: np.ndarray,
    is_color_frame: bool = False,
    with_radius: bool = True,
    size_kernel_from_image: bool = True,
    test_point_sources: bool = True,
    saturation_level: float | None = None,
) -> tuple[list[dict], list[dict]]:
    """Find the stars of an image the way the astrometry run does.

    The run (`StarIdentifier.detect_stars`) and the viewer's detection
    overlay both call this one function, so the markers the viewer draws are
    the stars the run finds. A color frame is averaged in blocks first. A
    black-and-white frame sizes the finder's kernel from the star width
    measured in the image. Then the finder runs, two reports of one star
    are merged into one, and each detection is tested for being a point
    source: an extended one (a galaxy core or knot) is dropped from the
    returned list (see `point_source_test`). A kept detection carries its
    scores in ``point_source`` (``probability``, ``qfit``, ``cfit``, ``snr``,
    ``status``). What was dropped, and the warnings of the test, are left on
    ``detector.last_point_source_report``. The test needs a black-and-white
    frame; a color frame is searched on its binned copy and not tested.

    Parameters
    ----------
    detector : `SourceDetector`
        The star finder. Its ``fwhm`` is set from the image when the width
        can be measured, so the caller may read the width actually used.
    data : `numpy.ndarray`
        The image to search, two-dimensional.
    is_color_frame : `bool`, optional
        True if the image started as a color image.
    with_radius : `bool`, optional
        Whether to measure each star's ``radius_px``. The run reads it. The
        viewer's overlay does not, and skipping it saves most of the time.
        The stars, their positions and their fluxes are the same either way.
    size_kernel_from_image : `bool`, optional
        Whether a black-and-white frame sizes the kernel from its measured
        star width, as the run does. `False` keeps the detector's own
        ``fwhm``, for a caller that chose the width.
    test_point_sources : `bool`, optional
        Whether to drop the extended detections. `False` returns what the
        finder found, as the frame measurement, the star-width measurement,
        stacking alignment, asteroid detection and live centering need it.
    saturation_level : `float`, optional
        The pixel level at which stars saturate, for the point-source test,
        which does not test a saturated star. `None` looks for the level
        stack's saturation plateau in ``data`` (see
        `find_saturation_plateau_ceiling`); where there is none, no source is
        called saturated.

    Returns
    -------
    sources : `list` [`dict`]
        Everything the finder reported.
    unique_sources : `list` [`dict`]
        The same list with each star reported twice merged into one.
    """
    detector.last_point_source_report = None
    if is_color_frame and data is not None:
        bin_factor = resolve(COLOR_DETECTION_BIN_FACTOR).value
        binned = _block_average(data, bin_factor)
        sources = detector.detect(binned, with_radius=with_radius)
        unique_sources = detector.deduplicate(sources)
        _rescale_source_centroids(sources, bin_factor)
        _rescale_source_centroids(unique_sources, bin_factor)
        return sources, unique_sources

    try:
        blob_width = (
            measure_blob_width_from_data(data) if data is not None and size_kernel_from_image else None
        )
    except DATA_ERRORS as width_error:
        logger.debug(
            "Could not measure the detection kernel width, keeping the configured default: %s",
            width_error,
        )
        blob_width = None
    if blob_width is not None:
        logger.debug("Sizing the detection kernel from the measured blob width: %.2fpx", blob_width)
        detector.fwhm = blob_width

    sources = detector.detect(data, with_radius=with_radius)
    # A bright source wider than the kernel (the zero order of a bright star
    # in a spectral stack) can fail the finder's roundness window; look again
    # at a wider kernel for such sources.
    extra_sources = detector.detect_bright_wide_sources(data, sources, with_radius=with_radius)
    if extra_sources:
        logger.info("Found %s bright wide source(s) the frame's kernel missed.", len(extra_sources))
        sources = sorted([*sources, *extra_sources], key=lambda source: source.get("flux", 0.0), reverse=True)
    unique_sources = detector.deduplicate(sources)
    if test_point_sources:
        unique_sources = _drop_extended_sources(detector, data, unique_sources, saturation_level)
    return sources, unique_sources


def _drop_extended_sources(
    detector: SourceDetector,
    data: np.ndarray,
    unique_sources: list[dict],
    saturation_level: float | None,
) -> list[dict]:
    """Score the detections as point sources and drop the extended ones.

    Each detection gets a ``point_source`` entry (plain numbers and text;
    `None` where a value was not measured). A detection whose probability is
    below `POINT_SOURCE_DROP_PROBABILITY` leaves the list and goes to the
    report with its scores and the reason. The report is left on
    ``detector.last_point_source_report``.

    Parameters
    ----------
    detector : `SourceDetector`
        The finder that has just searched ``data``.
    data : `numpy.ndarray`
        The image the finder searched.
    unique_sources : `list` [`dict`]
        The merged detections.
    saturation_level : `float` or `None`
        The saturation level, or `None` to look for a plateau in ``data``.

    Returns
    -------
    kept : `list` [`dict`]
        The detections that stay, brightest first.
    """
    image = detector.last_background_subtracted
    noise = detector.last_background_noise
    if not unique_sources or image is None or noise is None:
        return unique_sources
    if saturation_level is None:
        saturation_level = find_saturation_plateau_ceiling(data)
    width = measure_star_width(image, unique_sources, float(detector.fwhm), saturation_level)
    if width is None:
        report = PointSourceReport(
            warnings=["Detections were not tested as point sources: the star width could not be measured."]
        )
        detector.last_point_source_report = report
        logger.debug(report.warnings[0])
        return unique_sources
    scores = score_point_sources(image, unique_sources, float(noise), width, saturation_level)
    threshold = float(resolve(POINT_SOURCE_DROP_PROBABILITY).value)
    kept: list[dict] = []
    report = PointSourceReport(method=scores.method)
    if scores.warning:
        report.warnings.append(scores.warning)
    for index, source in enumerate(unique_sources):
        entry = {
            "probability": optional_float(float(scores.probability[index])),
            "qfit": optional_float(float(scores.qfit[index])),
            "cfit": optional_float(float(scores.cfit[index])),
            "snr": optional_float(float(scores.snr[index])),
            "status": scores.status[index],
        }
        source["point_source"] = entry
        if scores.status[index] == "tested":
            report.tested_count += 1
        if entry["probability"] is not None and entry["probability"] < threshold:
            dropped = dict(source)
            dropped["point_source"] = {**entry, "status": STATUS_DROPPED}
            dropped["drop_reason"] = (
                f"extended: probability {entry['probability']:.3f} of being a point source "
                f"is below {threshold:g}"
            )
            report.dropped.append(dropped)
        else:
            kept.append(source)
    if report.dropped:
        report.warnings.append(f"{len(report.dropped)} detections dropped as extended.")
        logger.info("Dropped %s detection(s) as extended (point-source test).", len(report.dropped))
    detector.last_point_source_report = report
    return kept
