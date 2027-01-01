"""Purpose: Find the stars of one image.

Description: `find_image_stars` is the owner of ``visualization.find_stars``.
It runs the astrometry run's star finder (`star_detection`) or the plain
shared finder (`star_finding`).

An image argument is a FITS path, a frame record or a pixel array. Every
position is in 1-based pixels (as in FITS and DS9). A raw color mosaic (a
one-plane frame whose header names a Bayer pattern, ``BAYERPAT``) is refused
unless the caller passes ``debayer=True``; it is then searched as a color
image of 2 by 2 super-pixels (red, the mean of the two greens, blue), and
positions and widths are given back in the raw frame's pixels. An array
carries no header, so it is taken as it is. Nothing is stored.
"""

import os
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from astrometricslib._internal.drivers.fits_access import (
    collapse_to_2d,
    read_header,
    read_header_and_data,
)
from astrometricslib.foundation.errors import InvalidArgumentError, NotFoundError
from astrometricslib.models.quality.detections import PointSourceScore, StarDetection
from astrometricslib.models.quality.image_measurements import (
    FoundStars,
)
from astrometricslib.models.target import FrameRecord
from astrometricslib.pipelines.shared.quality.star_profile_fitting import BAYER_CELL_SIZE_PX
from astrometricslib.utilities.frame_identity import filter_is_spectral

__all__ = [
    "FINDERS",
    "ImageInput",
    "find_image_stars",
]

ImageInput = str | os.PathLike[str] | FrameRecord | np.ndarray
"""A FITS path, a frame record or a pixel array (2-D, or channels first)."""

FINDERS = ("astrometry", "daofind")
"""The star finders `find_image_stars` offers."""

_CHANNEL_NAMES = ("red", "green", "blue")


@dataclass(frozen=True)
class _Image:
    """An image argument read into floating-point pixels.

    Attributes
    ----------
    pixels : `numpy.ndarray`
        2-D, or color channels first.
    header : `Any`
        The FITS header, or `None` for an array.
    cell : `int`
        1, or 2 when a raw mosaic was turned into super-pixels.
    """

    pixels: np.ndarray
    header: Any
    cell: int = 1

    def to_image_pixel(self, value: float) -> float:
        """Move a 1-based position on the measured plane onto the image given.

        Returns
        -------
        position : `float`
            The 1-based position on the image as stored.
        """
        return (value - 0.5) * self.cell + 0.5

    def to_measured_pixel(self, value: float) -> float:
        """Move a 1-based position on the image given onto the measured plane.

        Returns
        -------
        position : `float`
            The 1-based position on the measured plane.
        """
        return (value - 0.5) / self.cell + 0.5


def _superpixel_channels(plane: np.ndarray, pattern: str) -> np.ndarray:
    """Turn a raw color mosaic into red, green and blue 2 by 2 super-pixels.

    Parameters
    ----------
    plane : `numpy.ndarray`
        The raw mosaic, 2-D.
    pattern : `str`
        The Bayer layout of the top-left 2 by 2 block in row order, such as
        ``"RGGB"``.

    Returns
    -------
    cube : `numpy.ndarray`
        Shape (3, height // 2, width // 2): red, the mean of the two greens,
        and blue.

    Raises
    ------
    InvalidArgumentError
        If the pattern is not one red, two green and one blue letter.
    """
    pattern = pattern.strip().upper()
    if sorted(pattern) != ["B", "G", "G", "R"]:
        raise InvalidArgumentError(f"BAYERPAT {pattern!r} is not a red, green and blue Bayer layout.")
    rows = plane.shape[0] - plane.shape[0] % BAYER_CELL_SIZE_PX
    columns = plane.shape[1] - plane.shape[1] % BAYER_CELL_SIZE_PX
    trimmed = plane[:rows, :columns]
    blocks: dict[str, list[np.ndarray]] = {letter: [] for letter in "RGB"}
    for position, letter in enumerate(pattern):
        blocks[letter].append(trimmed[position // 2 :: 2, position % 2 :: 2])
    return np.stack([np.mean(blocks[letter], axis=0) for letter in "RGB"])


def _read(image: ImageInput, debayer: bool) -> _Image:
    """Read an image argument; refuse a raw mosaic unless asked to debayer.

    Parameters
    ----------
    image : `str`, `os.PathLike` or `numpy.ndarray`
        A FITS path or a pixel array.
    debayer : `bool`
        Turn a raw color mosaic into 2 by 2 super-pixels instead of
        refusing it.

    Returns
    -------
    image : `_Image`
        The pixels as 64-bit floats, the header and the super-pixel size.

    Raises
    ------
    NotFoundError
        If a path names no file.
    InvalidArgumentError
        If the file holds no pixels, the array is not 2-D or 3-D, a raw
        color mosaic is given without ``debayer=True``, or ``debayer=True``
        is given for an image that is not a raw mosaic.
    """
    header = None
    if isinstance(image, FrameRecord):
        image = image.path
    if isinstance(image, np.ndarray):
        if debayer:
            raise InvalidArgumentError("debayer=True needs a FITS path: an array has no BAYERPAT card.")
        pixels = image
    else:
        path = os.fspath(image)
        if not os.path.isfile(path):
            raise NotFoundError(f"No image at {path}.")
        header, pixels = read_header_and_data(path)
        if pixels is None:
            raise InvalidArgumentError(f"{path} holds no pixels.")
    pixels = np.asarray(pixels, dtype=np.float64)
    if pixels.ndim not in (2, 3):
        raise InvalidArgumentError(f"An image must be 2-D or 3-D, not {pixels.ndim}-D.")
    pattern = str(header.get("BAYERPAT", "")).strip() if header is not None else ""
    mosaic = bool(pattern) and pixels.ndim == 2
    if mosaic and not debayer:
        raise InvalidArgumentError(
            f"{os.fspath(image)} is a raw color mosaic (BAYERPAT={pattern}). Its pixels sit behind "
            "red, green and blue filters, so they cannot be measured as one image. Pass debayer=True "
            "to measure it as 2 by 2 color super-pixels."
        )
    if debayer and not mosaic:
        raise InvalidArgumentError("debayer=True applies only to a raw color mosaic (a BAYERPAT card).")
    if mosaic:
        return _Image(_superpixel_channels(pixels, pattern), header, BAYER_CELL_SIZE_PX)
    return _Image(pixels, header)


def _source_positions(sources: list[dict[str, Any]]) -> np.ndarray:
    """Give the 0-based ``(x, y)`` of finder sources, in either key spelling.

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


def find_image_stars(
    image: ImageInput,
    *,
    finder: Literal["astrometry", "daofind"] = "astrometry",
    fwhm_px: float | None = None,
    threshold_sigma: float | None = None,
    isolation_px: float | None = None,
    debayer: bool = False,
) -> FoundStars | None:
    """Find the stars in an image with one of the library's star finders.

    ``"astrometry"`` (the default) is the finder the astrometry run uses: it
    subtracts a sky map that follows the image, merges a star reported twice,
    searches a color image on an averaged smaller copy, and sizes its
    template from the image's own star width unless ``fwhm_px`` is given. Its
    roundness limits leave out stretched shapes such as nebula filaments, and
    its point-source test drops galaxy cores and knots (each star keeps its
    ``point_source`` scores). ``"daofind"`` is the plain shared finder
    (DAOStarFinder) the frame measurement uses: one sky level as
    `measure_image_sky` measures it, every roundness kept (so a trailed star
    is found), a color image searched on the mean of its channels.
    For a FITS path with no other argument, ``"astrometry"`` is the run's own
    search, saved for reuse (first the ``<stack>_detections.json`` the run
    saves beside a stack, then a copy in the cache folder) and with the
    image's star width and the photometry circle size. Nothing else is
    stored.

    Parameters
    ----------
    image : `str` or `numpy.ndarray`
        A FITS path, or a pixel array (2-D, or color channels first).
    finder : {``"astrometry"``, ``"daofind"``}, optional
        The finder.
    fwhm_px : `float`, optional
        The expected star width across its middle, in pixels. It sizes
        the template. The finder's own width when left out (for
        ``"astrometry"`` on a one-channel image, the image's measured
        star width).
    threshold_sigma : `float`, optional
        How many noise levels above the sky a star must stand. The
        finder's registered threshold (5) when left out.
    isolation_px : `float`, optional
        When given, a star with another found star within this many
        pixels is left out, so its light is not mixed with a neighbor's.
    debayer : `bool`, optional
        Search a raw color mosaic as 2 by 2 color super-pixels.

    Returns
    -------
    stars : `FoundStars` or `None`
        Fields: ``finder``, ``sky_level``, ``noise``,
        ``kernel_fwhm_px``, ``threshold_sigma``, ``binned_on_color``,
        ``debayered``, ``stars`` (brightest first, each with ``x`` and
        ``y`` in 1-based pixels, ``flux`` and ``merged``) and
        ``star_count``. The model says what ``flux`` is. `None` when a
        ``"daofind"`` search cannot measure the sky.

    Raises
    ------
    InvalidArgumentError
        If the finder is unknown, or a width, threshold or isolation
        distance is not above zero.
    """
    from astrometricslib.foundation.arguments import check_choice

    check_choice("finder", finder, FINDERS)
    for name, value in (
        ("fwhm_px", fwhm_px),
        ("threshold_sigma", threshold_sigma),
        ("isolation_px", isolation_px),
    ):
        if value is not None and not float(value) > 0.0:
            raise InvalidArgumentError(f"{name} must be above zero.")
    saved = _saved_run_search(image, finder, fwhm_px, threshold_sigma, isolation_px, debayer)
    if saved is not None:
        return saved
    read = _read(image, debayer)
    if finder == "astrometry":
        found = _find_with_astrometry_finder(read, fwhm_px, threshold_sigma)
    else:
        found = _find_with_daofind(read, fwhm_px, threshold_sigma)
    if found is None:
        return None
    sources, settings = found
    positions = _source_positions(sources)
    if isolation_px is not None and len(sources):
        from astrometricslib.pipelines.shared.star_finding import isolated_sources

        keep = isolated_sources(positions, float(isolation_px) / read.cell)
        sources = [source for source, kept in zip(sources, keep, strict=True) if kept]
        positions = positions[keep]
    stars = [
        StarDetection(
            x=read.to_image_pixel(float(x) + 1.0),
            y=read.to_image_pixel(float(y) + 1.0),
            flux=float(source.get("flux", 0.0)),
            merged=int(source.get("merged_detection_count", 1)) > 1,
            point_source=PointSourceScore(**source["point_source"]) if "point_source" in source else None,
        )
        for (x, y), source in zip(positions, sources, strict=True)
    ]
    return FoundStars(finder=finder, stars=stars, star_count=len(stars), debayered=read.cell > 1, **settings)


def _saved_run_search(
    image: ImageInput,
    finder: str,
    fwhm_px: float | None,
    threshold_sigma: float | None,
    isolation_px: float | None,
    debayer: bool,
) -> FoundStars | None:
    """Answer an astrometry search of one file from the run's saved list.

    The run's own search (the defaults, on a FITS path that is not a raw color
    mosaic) is read from the saved detection list when it is valid, or made
    and saved. Any other search is not saved and is made by the caller.

    Parameters
    ----------
    image : `str`, `os.PathLike`, `FrameRecord` or `numpy.ndarray`
        The image argument of `find_image_stars`.
    finder : `str`
        The finder asked for.
    fwhm_px, threshold_sigma, isolation_px : `float` or `None`
        The overrides asked for.
    debayer : `bool`
        Whether a raw mosaic was to be debayered.

    Returns
    -------
    found : `FoundStars` or `None`
        The saved or new list, or `None` when this search is not the run's own.
    """
    if (
        finder != "astrometry"
        or isinstance(image, np.ndarray)
        or fwhm_px is not None
        or threshold_sigma is not None
        or isolation_px is not None
        or debayer
    ):
        return None
    path = os.fspath(image.path if isinstance(image, FrameRecord) else image)
    if not os.path.isfile(path):
        return None
    from astrometricslib._internal.drivers.fits_access import FITS_READ_ERRORS
    from astrometricslib.pipelines.astrometry.processing.detections import measure_detections_in_file

    try:
        header = read_header(path, first_hdu_only=True)
    except FITS_READ_ERRORS:
        return None
    if str(header.get("BAYERPAT", "")).strip() and int(header.get("NAXIS", 2) or 2) == 2:
        # A raw color mosaic is refused by `_read` unless it is debayered.
        return None
    return measure_detections_in_file(path)


def _find_with_astrometry_finder(
    read: _Image, fwhm_px: float | None, threshold_sigma: float | None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run the astrometry run's star finder.

    Returns
    -------
    sources : `list` [`dict`]
        The merged sources, 0-based positions on the measured plane.
    settings : `dict`
        The `FoundStars` fields that describe the search.
    """
    from astrometricslib.pipelines.astrometry.pre_processing.source_detection import SourceDetector
    from astrometricslib.pipelines.astrometry.processing.star_detection import find_unique_stars

    color = read.pixels.ndim == 3
    detector = SourceDetector(
        fwhm=None if fwhm_px is None else float(fwhm_px) / read.cell,
        threshold_sigma=None if threshold_sigma is None else float(threshold_sigma),
        keep_close_pairs=True,
    )
    _, unique = find_unique_stars(
        detector,
        collapse_to_2d(read.pixels),
        is_color_frame=color,
        with_radius=False,
        size_kernel_from_image=fwhm_px is None,
        # A spectrum image's stars are streaks, so none is tested as a point
        # source. An array has no header to say so.
        test_point_sources=read.header is None or not filter_is_spectral(read.header.get("FILTER")),
    )
    return unique, {
        "sky_level": None,
        "noise": float(detector.last_background_noise or 0.0),
        "kernel_fwhm_px": float(detector.fwhm),
        "threshold_sigma": float(detector.threshold_sigma),
        "binned_on_color": color,
    }


def _find_with_daofind(
    read: _Image, fwhm_px: float | None, threshold_sigma: float | None
) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
    """Run the plain shared finder on one sky level.

    Returns
    -------
    found : `tuple` or `None`
        The sources (0-based positions on the measured plane) and the
        `FoundStars` fields that describe the search, or `None` when the
        sky cannot be measured.
    """
    from astrometricslib.foundation.parameters import resolve
    from astrometricslib.pipelines.astrometry.pre_processing.source_detection import (
        SOURCE_DETECTOR_KERNEL_FWHM_PX,
    )
    from astrometricslib.pipelines.shared.image_scaling import measure_sky_background
    from astrometricslib.pipelines.shared.quality.star_profile_fitting import (
        STAR_FINDER_THRESHOLD_SIGMA,
    )
    from astrometricslib.pipelines.shared.star_finding import find_sources_above_background

    width = (
        float(resolve(SOURCE_DETECTOR_KERNEL_FWHM_PX).value)
        if fwhm_px is None
        else float(fwhm_px) / read.cell
    )
    threshold = (
        float(resolve(STAR_FINDER_THRESHOLD_SIGMA).value)
        if threshold_sigma is None
        else float(threshold_sigma)
    )
    plane = collapse_to_2d(read.pixels)
    measured = measure_sky_background(plane)
    if measured is None or not measured[1] > 0.0:
        return None
    sky, noise = measured
    sources = find_sources_above_background(
        np.nan_to_num(plane - sky),
        noise=noise,
        expected_fwhm_px=width,
        threshold_sigma=threshold,
        roundness_range=None,
    )
    return sources, {
        "sky_level": float(sky),
        "noise": float(noise),
        "kernel_fwhm_px": width,
        "threshold_sigma": threshold,
        "binned_on_color": False,
    }
