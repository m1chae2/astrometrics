"""Showing what the astrometry run's star finder detects in one image.

The viewer's Detections overlay needs the stars the run would find in an
image, computed now from the pixels, so it works on every image without
running the analysis again. This module reads one file and calls
`find_unique_stars`, the same function `StarIdentifier.detect_stars` calls,
so the two cannot drift apart. The viewer never reads a star's own radius,
so the finder is asked to skip it, which is most of the time. The finder
drops the extended detections (galaxy cores and knots, see
`point_source_test`); the saved file keeps them, with their scores and the
reason, so an overlay or an audit can show them. On a plate-solved image, a
dropped detection that a bright catalog star sits on is listed with the stars
after all (see `catalog_matching.keep_bright_star_detections`).

A finished list is kept so the next request is instant. The astrometry run
saves its list next to a stack (``<stack>_detections.json``, derived data in
the stacks folder). Any other image, or a stack with no such file, gets a copy
in the app's cache folder. Each copy carries the file's size and modification
time and the finder's settings. It is used only while all of them still match,
so a changed file or a changed setting always finds the stars again. Nothing
is ever written next to a raw frame.

The photometry circle is sized from this image's own star width, which Siril
measures, so it fits the stars on screen whichever
setup is active. Only when no star can be measured does it fall back to the
active setup's typical width. The finder itself is built exactly as the run
builds it: for a mono image it sizes its kernel from the image's measured
blob width, and for a color image it uses the setup's width.
"""

import hashlib
import logging
import os
from typing import Any

import numpy as np

from astrometricslib._internal.drivers.fits_access import collapse_to_2d
from astrometricslib._internal.drivers.image import AstrometricsImage
from astrometricslib.foundation.errors import InvalidArgumentError
from astrometricslib.foundation.parameter_context import setup_parameter_context
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.paths import scratch_directory
from astrometricslib.foundation.run_bases import StarWidthEstimator, record_star_width, star_width_on_scale
from astrometricslib.models.quality.detections import PointSourceScore, StarDetection
from astrometricslib.models.quality.image_measurements import FoundStars
from astrometricslib.pipelines.astrometry.pre_processing.source_detection import (
    SOURCE_DETECTOR_KERNEL_FWHM_PX,
    SOURCE_DETECTOR_ROUNDNESS_RANGE,
    VIEWING_SEPARATION_KERNEL_WIDTHS,
    SourceDetector,
)
from astrometricslib.pipelines.astrometry.processing.catalog_matching import (
    BRIGHT_STAR_KEEP_BRIGHTEST_COUNT,
    BRIGHT_STAR_KEEP_BRIGHTEST_SHARE,
    BRIGHT_STAR_KEEP_MAGNITUDE,
    keep_bright_star_detections,
)
from astrometricslib.pipelines.astrometry.processing.gaia_field_matching import read_observation_time
from astrometricslib.pipelines.astrometry.processing.point_source_test import (
    STATUS_KEPT_BRIGHT_STAR,
    PointSourceReport,
    point_source_settings,
)
from astrometricslib.pipelines.astrometry.processing.star_detection import (
    COLOR_DETECTION_BIN_FACTOR,
    ViewingStars,
    find_unique_stars,
)
from astrometricslib.pipelines.shared.local_star_names import epoch_of
from astrometricslib.pipelines.shared.quality.star_profile_fitting import STAR_FINDER_THRESHOLD_SIGMA
from astrometricslib.pipelines.shared.quality.star_shapes import measure_star_shapes
from astrometricslib.pipelines.shared.stack_sidecar import (
    read_stamped_record,
    sidecar_path,
    write_stamped_record,
)
from astrometricslib.utilities.frame_identity import filter_is_spectral
from astrometricslib.utilities.stack_labels import read_stack_wcs

__all__ = [
    "DETECTIONS_SIDECAR_SUFFIX",
    "find_star_centers",
    "measure_detections_in_file",
    "read_dropped_detections",
    "read_kept_extended_positions",
    "save_run_detections",
]

logger = logging.getLogger(__name__)

# What follows a stack's own name (without .fits) in the name of its saved
# detection list, like the other files kept next to a stack.
DETECTIONS_SIDECAR_SUFFIX = "_detections.json"

# Raise this when the layout of a saved list changes, or when a fix changes
# the positions it holds, so an old file is not read as a new one. Version 3:
# a color stack's single-star positions were scaled back twice, so most of its
# saved stars sat outside the image. Version 4: the list names the estimator
# of its star width. Version 5: extended detections are dropped and listed
# apart, and each kept star has its point-source scores.
DETECTIONS_FILE_VERSION = 5

# The key that holds the image's stamp (size and modification time) in a saved
# list.
_STAMP_KEY = "image_stamp"

# The cache folder keeps at most this many lists; the oldest are deleted.
DETECTIONS_CACHE_LIMIT = 200


def find_star_centers(data: np.ndarray) -> list[tuple[float, float]]:
    """List the stars the astrometry star finder finds in an image piece.

    The viewer's ring analysis uses this to find the neighbors of one star,
    on a small box around it. It is the same finder and the same merging of
    double reports as the Detections overlay, but it does not test for point
    sources: a small box has too few stars to build the star shape, and the
    neighbors of a star include extended ones.

    Parameters
    ----------
    data : `numpy.ndarray`
        A two-dimensional piece of an image.

    Returns
    -------
    centers : `list` [`tuple` [`float`, `float`]]
        The 0-based ``(column, row)`` of each star, as the finder gives it.
    """
    detector = SourceDetector(keep_close_pairs=True)
    _, unique_sources = find_unique_stars(detector, np.asarray(data, dtype=float), test_point_sources=False)
    return [
        (
            float(source.get("x_centroid", source.get("xcentroid"))),
            float(source.get("y_centroid", source.get("ycentroid"))),
        )
        for source in unique_sources
    ]


def measure_detections_in_file(path: str) -> FoundStars:
    """List the stars the astrometry run's star finder detects in an image.

    A saved list is used when it is still valid (see `_load_saved`): first
    the one the run saved next to a stack, then the one in the cache folder.
    Otherwise the finder runs and the result goes to the cache folder.

    Parameters
    ----------
    path : `str`
        A FITS image.

    Returns
    -------
    measurement : `FoundStars`
        The detected stars, brightest first, with the kernel width used, the
        image's star width and the photometry circle radius.

    Notes
    -----
    A file that does not exist raises `NotFoundError`. An image with no pixel
    data raises `InvalidArgumentError`.
    """
    saved = _load_saved(path, sidecar_path(path, DETECTIONS_SIDECAR_SUFFIX)) or _load_saved(
        path, _cache_path(path)
    )
    if saved is not None:
        return saved
    measurement, dropped = _find_detections(path)
    _write_saved(_cache_path(path), path, measurement, dropped, in_library=False)
    return measurement


def save_run_detections(path: str, viewing: ViewingStars | None = None) -> bool:
    """Save the viewing list of a stack, next to the stack.

    The run's own list is the separated list that plate solving needs, which
    drops the fainter star of a close pair. The viewer and the star naming
    need the pairs, so this saves the viewing list: the one the run found
    with its own list (``viewing``), or else one found now
    (`_find_detections`). Call it after the run has finished changing the
    file (it writes the solved coordinates into the header), so the saved
    size and modification time are the ones the viewer will see. Only a stack
    gets a file: a single frame belongs to the raw folders, where nothing is
    written.

    Parameters
    ----------
    path : `str`
        The stack's FITS file.
    viewing : `ViewingStars`, optional
        The viewing list the run found in this file's pixels (see
        `find_run_stars`). `None` finds it now.

    Returns
    -------
    saved : `bool`
        `True` when a file was written.
    """
    try:
        image = AstrometricsImage(path)
        if int(image.header.get("STACKCNT", 0) or 0) <= 1:
            return False
        if viewing is None:
            measurement, dropped = _find_detections(path)
        else:
            measurement = _build_measurement(path, image.header, viewing)
            dropped = (
                _dropped_records(viewing.report) if isinstance(viewing.report, PointSourceReport) else []
            )
    except (OSError, ValueError, TypeError, InvalidArgumentError) as error:
        logger.debug("Could not save the detection list of %s: %s", path, error)
        return False
    return _write_saved(sidecar_path(path, DETECTIONS_SIDECAR_SUFFIX), path, measurement, dropped)


def _find_detections(path: str) -> tuple[FoundStars, list[dict[str, Any]]]:
    """Run the star finder on an image and describe what it found.

    Parameters
    ----------
    path : `str`
        A FITS image.

    Returns
    -------
    measurement : `FoundStars`
        The detected stars.
    dropped : `list` [`dict`]
        The detections left out as extended, each with ``x`` and ``y`` in
        1-based pixels, ``flux``, ``point_source`` (its scores, status
        ``"dropped"``) and ``reason``.

    Notes
    -----
    An image with no pixel data raises `InvalidArgumentError` (see
    `_plane_of`).
    """
    image = AstrometricsImage(path)
    data, is_color_frame = _plane_of(image)
    # The finder is built exactly as the run builds it, so the markers are
    # the stars a run finds. The run reads each star's radius; the viewer
    # does not, so it is skipped here.
    detector = SourceDetector(keep_close_pairs=True)
    # A spectrum image's stars are streaks: none is tested as a point source.
    _, unique_sources = find_unique_stars(
        detector,
        data,
        is_color_frame=is_color_frame,
        with_radius=False,
        test_point_sources=not filter_is_spectral(image.header.get("FILTER")),
    )
    report = detector.last_point_source_report
    viewing = ViewingStars(
        sources=unique_sources,
        report=report if isinstance(report, PointSourceReport) else None,
        kernel_fwhm_px=float(detector.fwhm),
        noise=float(detector.last_background_noise or 0.0),
        threshold_sigma=float(detector.threshold_sigma),
        binned_on_color=is_color_frame,
    )
    wcs = read_stack_wcs(path) if viewing.report is not None else None
    if wcs is not None:
        height, width = data.shape
        viewing.sources, _ = keep_bright_star_detections(
            viewing.sources,
            viewing.report,
            wcs,
            width,
            height,
            epoch=epoch_of(read_observation_time(image.header)),
        )
    measurement = _build_measurement(path, image.header, viewing)
    dropped = _dropped_records(viewing.report) if viewing.report is not None else []
    return measurement, dropped


def _plane_of(image: AstrometricsImage) -> tuple[np.ndarray, bool]:
    """Give the one plane of pixels the finder searches, as the run reads it.

    Parameters
    ----------
    image : `AstrometricsImage`
        The opened image.

    Returns
    -------
    data : `numpy.ndarray`
        The two-dimensional pixels. The channels of a color frame are
        averaged into one plane.
    is_color_frame : `bool`
        Whether the image was a color frame.

    Raises
    ------
    InvalidArgumentError
        If the image has no pixel data.
    """
    raw = image.data
    if raw is None or np.asarray(raw).size == 0:
        raise InvalidArgumentError("The image has no pixel data.")
    # The run reads the image, averages the channels of a color frame into
    # one plane, and tells the finder it was color. Do the same.
    is_color_frame = np.asarray(raw).ndim == 3
    data = collapse_to_2d(raw) if is_color_frame else raw
    data = np.asarray(data, dtype=float)
    if data.ndim != 2:
        raise InvalidArgumentError("The image has no pixel data.")
    return data, is_color_frame


def _dropped_records(report: PointSourceReport) -> list[dict[str, Any]]:
    """Describe the dropped detections as they are saved.

    Parameters
    ----------
    report : `PointSourceReport`
        What the point-source test did.

    Returns
    -------
    dropped : `list` [`dict`]
        One plain record for each dropped detection.
    """
    return [
        {
            "x": float(source.get("x_centroid", source.get("xcentroid"))) + 1.0,
            "y": float(source.get("y_centroid", source.get("ycentroid"))) + 1.0,
            "flux": float(source.get("flux", 0.0)),
            "point_source": source["point_source"],
            "reason": source["drop_reason"],
        }
        for source in report.dropped
    ]


def _build_measurement(path: str, header: Any, viewing: ViewingStars) -> FoundStars:
    """Turn the finder's stars into the result, with the circle size.

    The image's own star width is recorded in a context of its own, so it
    sizes the circle and nothing leaks into a run going on.

    Parameters
    ----------
    path : `str`
        The image.
    header : `astropy.io.fits.Header`
        Its header.
    viewing : `ViewingStars`
        The kept stars, with the finder's kernel width, noise and threshold,
        and whether it searched a binned copy.

    Returns
    -------
    measurement : `FoundStars`
        The result.
    """
    try:
        stack_frame_count = int(header.get("STACKCNT", 0) or 0)
    except TypeError, ValueError:
        stack_frame_count = 0
    estimator = StarWidthEstimator.STACK_SIRIL if stack_frame_count > 1 else StarWidthEstimator.FRAME_SIRIL
    # A person is waiting, so this does not queue behind a stack being made.
    measured_width_px = measure_star_shapes([path], wait_for_slot=False)[path].width_px

    with setup_parameter_context():
        record_star_width(measured_width_px, estimator)
        aperture_radius_px = _photometry_aperture_radius_px()

    star_width_px = (
        star_width_on_scale(float(measured_width_px), estimator) if measured_width_px is not None else None
    )

    detections = []
    for source in viewing.sources:
        x_zero_based = source.get("x_centroid", source.get("xcentroid"))
        y_zero_based = source.get("y_centroid", source.get("ycentroid"))
        score = source.get("point_source")
        detections.append(
            StarDetection(
                x=float(x_zero_based) + 1.0,
                y=float(y_zero_based) + 1.0,
                flux=float(source.get("flux", 0.0)),
                merged=int(source.get("merged_detection_count", 1)) > 1,
                point_source=PointSourceScore(**score) if isinstance(score, dict) else None,
            )
        )
    return FoundStars(
        finder="astrometry",
        sky_level=None,
        noise=viewing.noise,
        kernel_fwhm_px=viewing.kernel_fwhm_px,
        threshold_sigma=viewing.threshold_sigma,
        binned_on_color=viewing.binned_on_color,
        stars=detections,
        star_count=len(detections),
        star_width_px=star_width_px,
        star_width_estimator=estimator.value if star_width_px is not None else None,
        aperture_radius_px=aperture_radius_px,
    )


def _finder_settings() -> dict[str, Any]:
    """List the settings that decide which stars the finder reports.

    A saved list is valid only for the settings it was made with, so tuning
    one of them finds the stars again.

    Returns
    -------
    settings : `dict`
        The values, as plain data.
    """
    return {
        "threshold_sigma": float(resolve(STAR_FINDER_THRESHOLD_SIGMA).value),
        "kernel_fwhm_px": float(resolve(SOURCE_DETECTOR_KERNEL_FWHM_PX).value),
        "roundness_range": [float(value) for value in resolve(SOURCE_DETECTOR_ROUNDNESS_RANGE).value],
        "color_bin_factor": int(resolve(COLOR_DETECTION_BIN_FACTOR).value),
        "viewing_separation_kernel_widths": float(resolve(VIEWING_SEPARATION_KERNEL_WIDTHS).value),
        "point_source_test": point_source_settings(),
        "bright_star_keep": [
            float(resolve(BRIGHT_STAR_KEEP_MAGNITUDE).value),
            float(resolve(BRIGHT_STAR_KEEP_BRIGHTEST_SHARE).value),
            int(resolve(BRIGHT_STAR_KEEP_BRIGHTEST_COUNT).value),
        ],
    }


def _cache_path(path: str) -> str:
    """Give the path of an image's list in the cache folder.

    Parameters
    ----------
    path : `str`
        The image.

    Returns
    -------
    cache_path : `str`
        A file in ``<scratch folder>/detections``, named from the image's
        real path.
    """
    key = hashlib.sha256(os.path.realpath(path).encode("utf-8")).hexdigest()
    return os.path.join(scratch_directory(), "detections", f"{key}.json")


def _load_saved(path: str, saved_path: str) -> FoundStars | None:
    """Read a saved list, if it is for this file as it is now.

    Parameters
    ----------
    path : `str`
        The image.
    saved_path : `str`
        The saved file to read.

    Returns
    -------
    measurement : `FoundStars` or `None`
        The list, or `None` when there is no file, it cannot be read, or its
        version, image stamp or finder settings differ from now (see
        `stack_sidecar.read_stamped_record`).
    """
    record = read_stamped_record(saved_path, path, DETECTIONS_FILE_VERSION, _STAMP_KEY)
    if record is None or record.get("finder_settings") != _finder_settings():
        return None
    try:
        return FoundStars.model_validate(record["measurement"])
    except (ValueError, KeyError, TypeError) as error:
        logger.debug("Could not read the detection list %s: %s", saved_path, error)
        return None


def read_saved_dropped_detections(path: str) -> list[dict[str, Any]] | None:
    """List the extended detections from the saved file, if there is one.

    Unlike `read_dropped_detections`, this tells "no valid file" apart from
    "the file lists nothing dropped".

    Parameters
    ----------
    path : `str`
        The image. The list is read from the file saved next to a stack, else
        from the cache folder, when it is still valid (see `_load_saved`).

    Returns
    -------
    dropped : `list` [`dict`] or `None`
        Each with ``x`` and ``y`` in 1-based pixels, ``flux``,
        ``point_source`` (``probability``, ``qfit``, ``cfit``, ``snr`` and
        ``status`` ``"dropped"``) and ``reason``. Empty when a valid file
        lists nothing dropped (a color stack skips the test). `None` when
        there is no valid file, or it cannot be read.
    """
    for saved_path in (sidecar_path(path, DETECTIONS_SIDECAR_SUFFIX), _cache_path(path)):
        record = read_stamped_record(saved_path, path, DETECTIONS_FILE_VERSION, _STAMP_KEY)
        if record is not None and record.get("finder_settings") == _finder_settings():
            return list(record.get("dropped", []))
    return None


def read_kept_extended_positions(path: str) -> list[tuple[float, float]]:
    """List the saved detections that stay although their image is extended.

    Those are the ones a bright catalog star sits on (see
    `catalog_matching.keep_bright_star_detections`). Photometry never uses one
    as a comparison star. The list is read from the file saved next to the
    stack while the stack is unchanged; a later change of a finder setting
    does not discard it, since it says what the stored stars were made from.

    Parameters
    ----------
    path : `str`
        The stack.

    Returns
    -------
    positions : `list` [`tuple` [`float`, `float`]]
        The 0-based ``(column, row)`` of each. Empty when there is no saved
        file for the stack as it is.
    """
    saved_path = sidecar_path(path, DETECTIONS_SIDECAR_SUFFIX)
    record = read_stamped_record(saved_path, path, DETECTIONS_FILE_VERSION, _STAMP_KEY)
    if record is None:
        return []
    return [
        (float(star["x"]) - 1.0, float(star["y"]) - 1.0)
        for star in record.get("measurement", {}).get("stars", [])
        if (star.get("point_source") or {}).get("status") == STATUS_KEPT_BRIGHT_STAR
    ]


def read_dropped_detections(path: str) -> list[dict[str, Any]]:
    """List the detections the finder left out as extended, from the file.

    Parameters
    ----------
    path : `str`
        The image. The list is read from the file saved next to a stack, else
        from the cache folder, when it is still valid (see `_load_saved`).

    Returns
    -------
    dropped : `list` [`dict`]
        Each with ``x`` and ``y`` in 1-based pixels, ``flux``,
        ``point_source`` (``probability``, ``qfit``, ``cfit``, ``snr`` and
        ``status`` ``"dropped"``) and ``reason``. Empty when there is no valid
        file, or nothing was dropped.
    """
    return read_saved_dropped_detections(path) or []


def _write_saved(
    saved_path: str,
    path: str,
    measurement: FoundStars,
    dropped: list[dict[str, Any]],
    *,
    in_library: bool = True,
) -> bool:
    """Save a list with the image's stamp and the finder's settings.

    A failure to write is logged and ignored: the list is only a shortcut.

    Parameters
    ----------
    saved_path : `str`
        The file to write.
    path : `str`
        The image the list is for.
    measurement : `FoundStars`
        The list.
    dropped : `list` [`dict`]
        The detections left out as extended, with their scores.
    in_library : `bool`, optional
        `False` when ``saved_path`` is in the scratch cache.

    Returns
    -------
    written : `bool`
        `True` when the file was written.
    """
    contents = {
        "finder_settings": _finder_settings(),
        "measurement": measurement.model_dump(),
        "dropped": dropped,
    }
    written = write_stamped_record(
        saved_path, path, DETECTIONS_FILE_VERSION, _STAMP_KEY, contents, in_library=in_library
    )
    if written and os.path.basename(os.path.dirname(saved_path)) == "detections":
        _prune_cache(os.path.dirname(saved_path))
    return written


def _prune_cache(folder: str) -> None:
    """Delete the oldest lists when the cache folder holds too many.

    Parameters
    ----------
    folder : `str`
        The cache folder.
    """
    try:
        entries = [entry for entry in os.scandir(folder) if entry.name.endswith(".json")]
        if len(entries) <= DETECTIONS_CACHE_LIMIT:
            return
        entries.sort(key=lambda entry: entry.stat().st_mtime)
        for entry in entries[: len(entries) - DETECTIONS_CACHE_LIMIT]:
            os.remove(entry.path)
    except OSError:
        return


def _photometry_aperture_radius_px() -> float:
    """Give the radius of the circle photometry measures each star in.

    It is read in the caller's parameter context, so it follows the star
    width recorded there. The import is local because photometry is another
    pipeline: only this viewer helper needs its circle.

    Returns
    -------
    radius : `float`
        The radius in image pixels, the default of
        `measure_aperture_photometry`.
    """
    from astrometricslib.pipelines.photometry.pre_processing.frame_photometry import APERTURE_RADIUS_PX

    return float(resolve(APERTURE_RADIUS_PX).value)
