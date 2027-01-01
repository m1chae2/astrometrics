"""Finds the unique stars in an image and estimates how faint they reach.

`StarIdentifier.detect_stars` uses `find_unique_stars`: it runs the source
detector, bins a color (Bayer) frame first so the detector sees whole stars,
looks again at a wider kernel for bright wide sources, removes duplicate
detections and drops the extended ones (galaxy cores and knots) with the
point-source test (`point_source_test`). The astrometry run of a stack needs
two lists of one image: the solving list, whose stars lie at least the
finder's 2.5 kernel widths apart, and the viewing list, which keeps close
pairs. `find_run_stars` searches once with close pairs kept, tests that list
once, and takes the solving list from it (see `separated_sources`).
`estimate_faintest_detected_magnitude` reads how faint the detected stars go
from their catalog magnitudes, so the Gaia query depth can be checked against
it.
"""

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
from astropy.nddata import block_reduce
from scipy.spatial import cKDTree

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
from astrometricslib.pipelines.astrometry.pre_processing.source_detection import (
    SOURCE_DETECTOR_MERGE_KERNEL_WIDTHS,
    VIEWING_SEPARATION_KERNEL_WIDTHS,
    SourceDetector,
)
from astrometricslib.pipelines.astrometry.processing.point_source_test import (
    POINT_SOURCE_DROP_PROBABILITY,
    STATUS_DROPPED,
    STATUS_TESTED,
    PointSourceReport,
    measure_star_width,
    score_point_sources,
)
from astrometricslib.pipelines.photometry.processing.catalog_zero_point import CatalogBand, catalog_band_of
from astrometricslib.pipelines.shared.quality.saturation import find_saturation_plateau_ceiling
from astrometricslib.pipelines.shared.star_finding import separated_sources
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
        Every caller passes `False` for a spectrum image: its stars are
        streaks, so there is no star shape to test against.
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

    if size_kernel_from_image:
        _size_kernel_from_image(detector, data)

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


@dataclass
class ViewingStars:
    """The viewing list (close pairs kept) of one image, as a search found it.

    It is what the viewer's Detections overlay and the star naming read, so
    the astrometry run saves it next to a stack (see
    `detections.save_run_detections`).

    Parameters
    ----------
    sources : `list` [`dict`]
        The kept detections, brightest first, each with its ``point_source``
        scores when the test ran.
    report : `PointSourceReport` or `None`
        What the point-source test did to the list: the dropped detections
        and the warnings. `None` when the test did not run (a color frame or
        a spectrum image).
    kernel_fwhm_px : `float`
        The finder's kernel width, in pixels of the searched picture.
    noise : `float`
        The background noise of the searched picture.
    threshold_sigma : `float`
        The finder's threshold, in multiples of the noise.
    binned_on_color : `bool`
        Whether a color frame was searched on its binned copy.
    """

    sources: list[dict]
    report: PointSourceReport | None
    kernel_fwhm_px: float
    noise: float
    threshold_sigma: float
    binned_on_color: bool


@dataclass
class RunStars:
    """Both star lists of one image, from one search (see `find_run_stars`).

    Parameters
    ----------
    sources : `list` [`dict`]
        Everything the finder would report at the solving spacing.
    unique_sources : `list` [`dict`]
        The solving list: merged, extended detections dropped, brightest first.
    viewing : `ViewingStars`
        The viewing list, with close pairs.
    """

    sources: list[dict]
    unique_sources: list[dict]
    viewing: ViewingStars = field(repr=False)


def _size_kernel_from_image(detector: SourceDetector, data: np.ndarray | None) -> None:
    """Size the finder's kernel from the blob width measured in the image.

    Parameters
    ----------
    detector : `SourceDetector`
        The finder. Its ``fwhm`` is set when the width can be measured, else
        it keeps its own.
    data : `numpy.ndarray` or `None`
        The black-and-white image to measure.
    """
    try:
        blob_width = measure_blob_width_from_data(data) if data is not None else None
    except DATA_ERRORS as width_error:
        logger.debug(
            "Could not measure the detection kernel width, keeping the configured default: %s",
            width_error,
        )
        blob_width = None
    if blob_width is not None:
        logger.debug("Sizing the detection kernel from the measured blob width: %.2fpx", blob_width)
        detector.fwhm = blob_width


def find_run_stars(
    detector: SourceDetector,
    data: np.ndarray,
    is_color_frame: bool = False,
    saturation_level: float | None = None,
    test_point_sources: bool = True,
) -> RunStars:
    """Find the solving list and the viewing list of an image with one search.

    It gives what two calls of `find_unique_stars` give, one with
    ``detector`` and one with a close-pair finder (``keep_close_pairs``),
    but searches and runs the point-source test once:

    1. The finder searches with close pairs kept, as the viewing list needs.
    2. The solving list is the part of that search the finder would have kept
       at its own 2.5 kernel widths (`separated_sources`), at the very same
       positions and in the same brightness order. Only its stars get a
       ``radius_px``, as the run reads it.
    3. The bright wide sources are looked for once and compared with each
       list. Each list merges its own double reports, at its own distance.
    4. The point-source test scores the viewing list. Each star of the solving
       list takes the scores of the same detection in the viewing list, so
       its probability is the one measured among all the close pairs. A
       detection below `POINT_SOURCE_DROP_PROBABILITY` is dropped from each
       list.

    A color frame is searched on its binned copy and not tested, as
    `find_unique_stars` does.

    Parameters
    ----------
    detector : `SourceDetector`
        The solving finder, whose ``keep_close_pairs`` is not set. Its kernel
        is sized from the image, and it is left with the search's picture,
        noise and the solving list's point-source report, as after
        `find_unique_stars`.
    data : `numpy.ndarray`
        The image, two-dimensional.
    is_color_frame : `bool`, optional
        True if the image started as a color image.
    saturation_level : `float`, optional
        As for `find_unique_stars`.
    test_point_sources : `bool`, optional
        As for `find_unique_stars`. `False` skips step 4.

    Returns
    -------
    stars : `RunStars`
        Both lists.
    """
    detector.last_point_source_report = None
    if is_color_frame and data is not None:
        bin_factor = resolve(COLOR_DETECTION_BIN_FACTOR).value
        binned = _block_average(data, bin_factor)
        viewing_raw = detector.detect(binned, with_radius=False, close_pairs=True)
        solving_raw = _solving_part(detector, viewing_raw)
        detector.measure_radii(binned, solving_raw)
        viewing_unique = detector.deduplicate(viewing_raw, close_pairs=True)
        solving_unique = detector.deduplicate(solving_raw, close_pairs=False)
        for sources in (solving_raw, solving_unique, viewing_unique):
            _rescale_source_centroids(sources, bin_factor)
        return RunStars(
            sources=solving_raw,
            unique_sources=solving_unique,
            viewing=_viewing_stars(detector, viewing_unique, None, binned_on_color=True),
        )

    _size_kernel_from_image(detector, data)
    viewing_raw = detector.detect(data, with_radius=False, close_pairs=True)
    solving_raw = _solving_part(detector, viewing_raw)
    # As in `find_unique_stars`: a bright source wider than the kernel can fail
    # the finder's roundness window, so look again at a wider kernel.
    candidates = detector.bright_wide_candidates(data)
    viewing_sources = _with_wide_sources(
        viewing_raw, detector.wide_sources_away_from(candidates, viewing_raw)
    )
    solving_wide = detector.wide_sources_away_from(candidates, solving_raw)
    if solving_wide:
        logger.info("Found %s bright wide source(s) the frame's kernel missed.", len(solving_wide))
    solving_sources = _with_wide_sources(solving_raw, solving_wide)
    detector.measure_radii(data, solving_sources)
    viewing_unique = detector.deduplicate(viewing_sources, close_pairs=True)
    solving_unique = detector.deduplicate(solving_sources, close_pairs=False)

    viewing_kept = viewing_unique
    if test_point_sources:
        viewing_kept = _drop_extended_sources(detector, data, viewing_unique, saturation_level)
    viewing_report = detector.last_point_source_report
    solving_kept, solving_report = _carry_scores(
        solving_unique, viewing_unique, viewing_report, _viewing_merge_distance(detector)
    )
    detector.last_point_source_report = solving_report
    return RunStars(
        sources=solving_sources,
        unique_sources=solving_kept,
        viewing=_viewing_stars(detector, viewing_kept, viewing_report, binned_on_color=False),
    )


def _solving_part(detector: SourceDetector, viewing_raw: list[dict]) -> list[dict]:
    """Keep the detections of a close-pair search that a solving search finds.

    Parameters
    ----------
    detector : `SourceDetector`
        The finder that has just searched with close pairs kept.
    viewing_raw : `list` [`dict`]
        What it found, brightest first.

    Returns
    -------
    solving_raw : `list` [`dict`]
        Copies of the detections the finder keeps at its own spacing, in the
        same order, so a change to one never changes the viewing list.
    """
    image = detector.last_background_subtracted
    if image is None or not viewing_raw:
        return []
    separated = separated_sources(image, viewing_raw, expected_fwhm_px=float(detector.fwhm))
    return [dict(source) for source, keep in zip(viewing_raw, separated, strict=True) if keep]


def _with_wide_sources(sources: list[dict], wide: list[dict]) -> list[dict]:
    """Add the bright wide sources to a list, keeping it brightest first.

    Parameters
    ----------
    sources : `list` [`dict`]
        The finder's sources, brightest first.
    wide : `list` [`dict`]
        The wide sources to add.

    Returns
    -------
    sources : `list` [`dict`]
        ``sources`` itself when there is nothing to add, else a new list.
    """
    if not wide:
        return sources
    return sorted([*sources, *wide], key=lambda source: source.get("flux", 0.0), reverse=True)


def _viewing_merge_distance(detector: SourceDetector) -> float:
    """Give the distance at which the viewing list merges two reports.

    Parameters
    ----------
    detector : `SourceDetector`
        The finder.

    Returns
    -------
    distance : `float`
        In pixels, the distance `SourceDetector.deduplicate` uses for a list
        with close pairs.
    """
    return min(
        float(resolve(SOURCE_DETECTOR_MERGE_KERNEL_WIDTHS).value) * detector.fwhm,
        0.5 * float(resolve(VIEWING_SEPARATION_KERNEL_WIDTHS).value) * detector.fwhm,
    )


def _viewing_stars(
    detector: SourceDetector, sources: list[dict], report: PointSourceReport | None, binned_on_color: bool
) -> ViewingStars:
    """Describe the viewing list with the finder's numbers.

    Parameters
    ----------
    detector : `SourceDetector`
        The finder that searched.
    sources : `list` [`dict`]
        The kept viewing detections.
    report : `PointSourceReport` or `None`
        What the point-source test did to them.
    binned_on_color : `bool`
        Whether a color frame was searched on its binned copy.

    Returns
    -------
    viewing : `ViewingStars`
        The list and the numbers, copied so a later search cannot change
        them.
    """
    return ViewingStars(
        sources=sources,
        report=report,
        kernel_fwhm_px=float(detector.fwhm),
        noise=float(detector.last_background_noise or 0.0),
        threshold_sigma=float(detector.threshold_sigma),
        binned_on_color=binned_on_color,
    )


def _carry_scores(
    solving: list[dict],
    viewing: list[dict],
    viewing_report: object,
    merge_distance_px: float,
) -> tuple[list[dict], PointSourceReport | None]:
    """Give each solving detection the scores of the same viewing detection.

    Every solving detection is a viewing detection at the very same position.
    When the viewing list merged it into a brighter report, it takes that
    report's scores: the nearest viewing detection within the merge distance.

    Parameters
    ----------
    solving : `list` [`dict`]
        The merged solving list.
    viewing : `list` [`dict`]
        The merged viewing list as it was tested: every detection, kept or
        not, with its ``point_source`` entry.
    viewing_report : `PointSourceReport` or `None`
        The viewing list's report.
    merge_distance_px : `float`
        The distance at which the viewing list merges two reports.

    Returns
    -------
    kept : `list` [`dict`]
        The solving detections that stay.
    report : `PointSourceReport` or `None`
        What the test did to the solving list; `None` when it did not run.
    """
    if not isinstance(viewing_report, PointSourceReport):
        return solving, None
    scored = [index for index, source in enumerate(viewing) if isinstance(source.get("point_source"), dict)]
    if not scored or not solving:
        # The test could not run (no star width): nothing was scored.
        return solving, PointSourceReport(
            warnings=list(viewing_report.warnings), method=viewing_report.method
        )
    tree = cKDTree(_source_positions([viewing[index] for index in scored]))
    distances, nearest = tree.query(_source_positions(solving))
    for source, distance, index in zip(solving, distances, nearest, strict=True):
        if distance <= merge_distance_px:
            source["point_source"] = dict(viewing[scored[int(index)]]["point_source"])
    warnings = [warning for warning in viewing_report.warnings if "dropped as extended" not in warning]
    return _split_extended(solving, viewing_report.method, warnings)


def _source_positions(sources: list[dict]) -> np.ndarray:
    """Read the zero-based (x, y) of each detection.

    Parameters
    ----------
    sources : `list` [`dict`]
        The detections.

    Returns
    -------
    positions : `numpy.ndarray`
        Shape (n, 2).
    """
    return np.array(
        [
            (
                float(source.get("x_centroid", source.get("xcentroid"))),
                float(source.get("y_centroid", source.get("ycentroid"))),
            )
            for source in sources
        ],
        dtype=float,
    ).reshape(-1, 2)


def _split_extended(
    sources: list[dict], method: str, warnings: list[str]
) -> tuple[list[dict], PointSourceReport]:
    """Drop the scored detections whose probability is too low.

    Parameters
    ----------
    sources : `list` [`dict`]
        The detections, brightest first. A detection with no
        ``point_source`` entry stays.
    method : `str`
        The test's method, for the report.
    warnings : `list` [`str`]
        The test's own warnings, for the report.

    Returns
    -------
    kept : `list` [`dict`]
        The detections that stay, brightest first.
    report : `PointSourceReport`
        The dropped detections, each with its scores (status ``"dropped"``)
        and ``drop_reason``, the warnings and the tested count.
    """
    threshold = float(resolve(POINT_SOURCE_DROP_PROBABILITY).value)
    kept: list[dict] = []
    report = PointSourceReport(method=method, warnings=list(warnings))
    for source in sources:
        entry = source.get("point_source")
        if not isinstance(entry, dict):
            kept.append(source)
            continue
        if entry["status"] == STATUS_TESTED:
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
    return kept, report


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
    for index, source in enumerate(unique_sources):
        source["point_source"] = {
            "probability": optional_float(float(scores.probability[index])),
            "qfit": optional_float(float(scores.qfit[index])),
            "cfit": optional_float(float(scores.cfit[index])),
            "snr": optional_float(float(scores.snr[index])),
            "status": scores.status[index],
        }
    kept, report = _split_extended(unique_sources, scores.method, [scores.warning] if scores.warning else [])
    detector.last_point_source_report = report
    return kept
