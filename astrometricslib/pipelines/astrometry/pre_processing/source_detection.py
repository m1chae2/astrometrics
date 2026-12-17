"""SourceDetector: The shared tool used to find stars in photos.

Finding the bright dots in a picture is the first step astrometry needs
before it can match them to a star catalog, so that's where this lives.
Photometry, asteroid recovery, and spectroscopy also need to find stars
in a picture -- for their own reasons, with no catalog matching involved
-- so they import this directly too.
"""

import logging
from functools import lru_cache
from typing import Any

import numpy as np
from astropy.stats import SigmaClip, sigma_clipped_stats
from photutils.background import Background2D, MedianBackground
from scipy.ndimage import zoom

from astrometricslib._internal.drivers.fits_access import collapse_to_2d
from astrometricslib.foundation.parameters import resolve
from astrometricslib.foundation.run_bases import factor_for
from astrometricslib.models.tuned_parameter import (
    EquipmentKind,
    EvidenceStatus,
    HardcodedKind,
    ParameterRole,
    ParameterSource,
    RunBasis,
    TunedParameter,
)
from astrometricslib.pipelines.shared.quality.star_profile_fitting import STAR_FINDER_THRESHOLD_SIGMA
from astrometricslib.pipelines.shared.star_finding import find_sources_above_background
from astrometricslib.utilities.exceptions import DATA_ERRORS

logger = logging.getLogger(__name__)

# The roundness window of the detector. Real stars are round and nebular
# filaments are not, so a source outside (-0.6, 0.6) is dropped. Tightened from
# DAOStarFinder's (-1, 1) default on the Veil Nebula frame. The frame
# measurement passes no window, because it must keep trailed stars.
SOURCE_DETECTOR_ROUNDNESS_RANGE = TunedParameter(
    name="astrometry.source_detector_roundness_range",
    default=(-0.6, 0.6),
    unit="roundness",
    description="The roundness window a detected source must lie inside to count as a star.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="AST-D01",
)

# The star finder's kernel width when nothing better is known, in pixels.
# The astrometry stage sizes the kernel from the measured blob width of the
# frame (`fwhm.measure_blob_width_from_data`), the spread of all the light
# around the brightest stars. That reads about twice the star's FWHM and was
# validated (on the Bubble Nebula stack, 335 catalog matches and a
# 1.04 arcsec residual, against 181 and 5.0 arcsec with a FWHM-sized kernel).
# On the M 31 ASI 533MM stack of 2026-11-15 it read 4.04 px. This fallback
# (color frames, or when the blob width cannot be measured) keeps the old
# 4 px on the reference setup and follows the star width elsewhere: 4 px is
# 1.7 times the reference star width of 2.33 px.
SOURCE_DETECTOR_KERNEL_FWHM_PX = TunedParameter(
    name="astrometry.source_detector_kernel_fwhm_px",
    default=factor_for(4.0, RunBasis.STAR_WIDTH_PX),
    unit="px (× star width)",
    description="Star-finder kernel width used when the frame's blob width is not measured.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="AST-D01",
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=4.0,
)

# Detections closer than this many kernel widths are one star and are merged.
# The star finder already keeps its detections at least 2.5 kernel widths
# apart (photutils 3.0 and later), so on one image nothing merges: the step
# only removes a detection reported twice. It used to be 15 px, which on the
# M 31 stack of 2026-11-15 merged 2,038 of 11,134 detections, every one a
# separate star (the nearest two detections were 9.6 px apart), and placed
# the merged star at the average position, between two real stars.
SOURCE_DETECTOR_MERGE_KERNEL_WIDTHS = TunedParameter(
    name="astrometry.source_detector_merge_kernel_widths",
    default=1.0,
    unit="kernel widths",
    description="Detections closer than this many kernel widths are merged into one star.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="AST-D02",
)

# The closest two stars may lie when the list is for looking at or naming
# stars, not for plate solving, in kernel widths (about one star width). The
# solving list keeps the finder's 2.5 kernel widths, which drops the fainter
# star of a close pair; that is right for a plate solve (a pair is a poor
# anchor) but the viewer and the star naming must show both stars.
# One star width is also what the photometry neighbor list uses. Two stars
# nearer than about one width are not resolved by the finder's template.
# Validation: NGC 7331 stack, close companions next to brighter stars that
# Gaia confirms.
VIEWING_SEPARATION_KERNEL_WIDTHS = TunedParameter(
    name="astrometry.viewing_separation_kernel_widths",
    default=1.0,
    unit="kernel widths",
    description="Closest two detected stars may lie in the viewing and naming list; close pairs are kept.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="AST-D23",
    status=EvidenceStatus.MEASURED,
    measured_on=("NGC 7331",),
)

# A bright, wide source (the zero order of a bright star in a spectral stack
# is the case seen) can fail the finder's roundness window at the frame's own
# kernel width, because the source is wider than the kernel and the finder
# reads its flat, wide top as lopsided. On the Aldebaran spectral stack of
# 2026-11-28 the zero order (peak 0.9, half of its peak out to about 6 px)
# had roundness 0.64 and 0.56 at the 4 px kernel, outside the window of
# +-0.6, and passed at 8 px. So a second look is taken at this many
# times the kernel width, for the brightest sources only. Same finder, same
# sharpness and roundness windows.
WIDE_SOURCE_KERNEL_FACTOR = TunedParameter(
    name="astrometry.wide_source_kernel_factor",
    default=2.0,
    unit="× kernel width",
    description="Kernel width, as a multiple of the frame's, of the second look for bright wide sources.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="AST-25",
)

# The second look keeps a source only when its peak reaches this fraction of
# the frame's brightest pixel. It must be a bright source, because at the
# wider kernel the finder also finds clusters, nebula knots and galaxy cores.
# On the 28 test stacks the sources that this look added with a peak of
# 0.5 or more of the frame's brightest pixel were all bright stars; the
# globular cluster core of M 13 reached 0.10. 0.3 lies between the two.
WIDE_SOURCE_MINIMUM_PEAK_FRACTION = TunedParameter(
    name="astrometry.wide_source_minimum_peak_fraction",
    default=0.3,
    unit="× brightest pixel",
    description="Smallest peak, as a fraction of the frame's brightest pixel, of a bright wide source.",
    role=ParameterRole.EXCLUSION_CRITERIA,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="AST-25",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=(
        "Aldebaran",
        "Alcor",
        "Arcturus",
        "M 57",
        "Alnath",
        "Mirach",
        "M 13",
        "M 27",
        "Alhena",
        "Navi",
        "Deneb",
        "Schedar",
        "Mirfak",
        "Albireo",
        "Vega",
    ),
)

# Below this pixel count, background stats are computed on the full
# array -- subsampling only pays off once the full-array cost is
# large enough to matter, and small arrays don't have enough pixels
# for a subsample to stay statistically representative.
_BACKGROUND_STATS_SUBSAMPLE_MIN_PIXELS = 512 * 512
# Verified against real 4000x6000 M 81 subframes: a true-random 1/16
# sample matches the full-array sigma_clipped_stats mean/median/std
# within 0.05%, at ~20x lower cost. A *strided* subsample (data[::4,
# ::4]) was tried first and rejected -- it aliased with real spatial
# structure in the frame and came out 77% off on std.
_BACKGROUND_STATS_SAMPLE_FRACTION = TunedParameter(
    name="astrometry.background_stats_sample_fraction",
    default=1.0 / 16.0,
    unit="fraction of pixels",
    description="The share of pixels sampled to estimate the global background of a large image.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="AST-16",
    status=EvidenceStatus.PARTLY_MEASURED,
    measured_on=("NGC 6992", "M 81"),
)
# Seed for the random subsample above. The sample feeds the detection
# threshold, so an unseeded sample would nudge the threshold a little on
# every run, and a faint star near the cutoff could appear in one run and
# vanish in the next. A fixed seed makes two runs on the same frame give
# the same star list. The value itself is arbitrary.
BACKGROUND_SAMPLE_SEED = 20261010

# Background2D box size, in pixels, as a fraction of the image's
# shorter axis. Verified against a NGC 6992 (Veil Nebula) frame: a
# single global median/std (the previous approach) left smoothly-
# varying nebular glow un-subtracted, so DAOStarFinder's flat
# threshold treated bright filament structure as point sources --
# 194/196 detections came back with no SIMBAD/Gaia match (i.e. not
# real stars). A locally-varying background map absorbs that glow
# into "background" instead of candidate source flux. 1/20 keeps the
# box comfortably larger than a stellar FWHM while still tracking
# nebula-scale gradients.
_BACKGROUND_2D_BOX_FRACTION = TunedParameter(
    name="astrometry.background_2d_box_fraction",
    default=1.0 / 20.0,
    unit="× shorter image axis",
    description="Side of a background box, as a fraction of the image's shorter axis.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.RELATIVE,
    register_entry="AST-16",
)
# Stands for the smallest background box, which must stay several star
# widths across. It follows the star width: the value is a factor times the
# star width the run measured (20 on the reference setup).
_BACKGROUND_2D_BOX_MIN_PX = TunedParameter(
    name="astrometry.background_2d_box_min_px",
    default=factor_for(20, RunBasis.STAR_WIDTH_PX),
    unit="× star width",
    description="Smallest side of a background box.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.STAR_WIDTH_PX,
    reference_value=20,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="AST-16",
)
# Stands for the largest background box, which sets how finely a gradient is
# followed. It follows the image size: the value is a factor times the image
# size the run measured (200 on the reference setup).
_BACKGROUND_2D_BOX_MAX_PX = TunedParameter(
    name="astrometry.background_2d_box_max_px",
    default=factor_for(200, RunBasis.IMAGE_SHORT_SIDE_PX),
    unit="× image size",
    description="Largest side of a background box.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.DETERMINED_EACH_RUN,
    basis=RunBasis.IMAGE_SHORT_SIDE_PX,
    reference_value=200,
    equipment=frozenset({EquipmentKind.TELESCOPE, EquipmentKind.CAMERA}),
    register_entry="AST-16",
)
# Background2D needs several boxes per axis to interpolate a map at
# all; below this, per-box statistics are too noisy to be meaningful
# and we fall back to a single global background estimate.
_BACKGROUND_2D_MIN_BOXES_PER_AXIS = TunedParameter(
    name="astrometry.background_2d_min_boxes_per_axis",
    default=3,
    unit="boxes",
    description="Fewest background boxes along each axis for the 2D background map to be used.",
    role=ParameterRole.MEASUREMENT,
    source=ParameterSource.HARDCODED,
    kind=HardcodedKind.METHOD_CHOICE,
    register_entry="AST-16",
)

# A star's radius is the distance from its centre at which it falls to this
# fraction of its peak brightness above the background. 10% captures the
# visible disc without the faint wings that would make bright stars look
# enormous.
_STAR_RADIUS_PEAK_FRACTION = 0.1
# How far (pixels) around a star to look when measuring it; only pixels
# within half of this are counted, so a neighbouring star is not mistaken
# for part of this one.
_STAR_RADIUS_WINDOW_HALF_WIDTH_PX = 30


def background_sample_indices(pixel_count: int, seed: int = BACKGROUND_SAMPLE_SEED) -> np.ndarray:
    """Pick the random pixels used to estimate the global background.

    The same `seed` always gives the same pixels, so repeated detection
    runs on one frame use the same background estimate. The pixels are
    spread over the whole image, not taken from its first rows.

    Parameters
    ----------
    pixel_count : `int`
        The number of pixels in the (flattened) image.
    seed : `int`, optional
        Seed for the random generator. Defaults to
        `BACKGROUND_SAMPLE_SEED`.

    Returns
    -------
    indices : `numpy.ndarray`
        Distinct positions in the flattened image, one per sampled pixel.
        The sample holds `_BACKGROUND_STATS_SAMPLE_FRACTION` of the pixels.
    """
    sample_size = int(pixel_count * resolve(_BACKGROUND_STATS_SAMPLE_FRACTION).value)
    return np.random.default_rng(seed).choice(pixel_count, size=sample_size, replace=False)


def measure_star_radius_px(data: np.ndarray, x_centroid: float, y_centroid: float) -> float | None:
    """Measure how big a star looks in an image.

    Cuts out a small square around the star, takes the median of the cutout
    as the background, and finds the farthest pixel (near the star) that is
    still brighter than 10% of the star's peak. Bigger, brighter stars
    therefore get a bigger radius.

    Parameters
    ----------
    data : `numpy.ndarray`
        The 2-D image.
    x_centroid, y_centroid : `float`
        The star's centre, in pixels.

    Returns
    -------
    radius_px : `float` or `None`
        The star's radius in pixels, or `None` if it could not be measured.
    """
    half_width = _STAR_RADIUS_WINDOW_HALF_WIDTH_PX
    x_center, y_center = round(x_centroid), round(y_centroid)
    x_low, x_high = max(0, x_center - half_width), min(data.shape[1], x_center + half_width + 1)
    y_low, y_high = max(0, y_center - half_width), min(data.shape[0], y_center + half_width + 1)
    cutout = data[y_low:y_high, x_low:x_high]
    if cutout.size == 0 or not np.isfinite(cutout).any():
        return None
    background = float(np.nanmedian(cutout))
    peak = float(np.nanmax(cutout)) - background
    if peak <= 0:
        return None
    y_grid, x_grid = np.mgrid[y_low:y_high, x_low:x_high]
    distance = np.hypot(x_grid - x_centroid, y_grid - y_centroid)
    is_star_pixel = ((cutout - background) >= _STAR_RADIUS_PEAK_FRACTION * peak) & (
        distance <= half_width / 2
    )
    if not is_star_pixel.any():
        return None
    return round(float(distance[is_star_pixel].max()), 1)


@lru_cache(maxsize=32)
def _zoom_weight_matrix(mesh_length: int, box_size: int) -> np.ndarray:
    """Return the matrix that does one axis of photutils' mesh enlargement.

    ``scipy.ndimage.zoom`` is linear in its input, so zooming an identity
    matrix gives a matrix ``W`` with ``zoom(column) == W @ column`` for any
    column of that length. It uses the same settings photutils does (cubic
    spline, ``grid_mode=True``, ``reflect`` edges).

    Parameters
    ----------
    mesh_length : `int`
        Number of background boxes along the axis.
    box_size : `int`
        Side of one background box in pixels (the zoom factor).

    Returns
    -------
    weights : `numpy.ndarray`
        Array of shape ``(mesh_length * box_size, mesh_length)``.
    """
    return zoom(np.eye(mesh_length), (box_size, 1), order=3, mode="reflect", grid_mode=True)


def background_map_from_mesh(mesh: np.ndarray, box_size: int, shape: tuple[int, int]) -> np.ndarray | None:
    """Enlarge the coarse background grid to the picture size, quickly.

    Gives the same numbers as ``Background2D(...).background``, which calls
    ``scipy.ndimage.zoom`` on the whole picture-sized grid (about a third of
    the detection time). Because zoom is linear, two small matrix products
    do the same job: ``(Wy @ mesh) @ Wx.T``. The result is cropped to the
    picture and clipped to the mesh minimum and maximum, as photutils does.
    This also avoids photutils' interpolator path, which photutils 3.0
    deprecated.

    Parameters
    ----------
    mesh : `numpy.ndarray`
        The coarse background grid (``Background2D.background_mesh``).
    box_size : `int`
        Side of one background box in pixels.
    shape : `tuple` [`int`, `int`]
        Shape of the picture.

    Returns
    -------
    background : `numpy.ndarray` or `None`
        The picture-sized background, or `None` when the inputs are not the
        plain case (non-finite or non-float mesh, or a grid too small for
        the picture). The caller then uses photutils' own map.
    """
    mesh = np.asarray(mesh)
    if (
        mesh.ndim != 2
        or mesh.dtype != np.float64
        or not np.all(np.isfinite(mesh))
        or mesh.shape[0] * box_size < shape[0]
        or mesh.shape[1] * box_size < shape[1]
    ):
        return None
    if np.ptp(mesh) == 0:
        return np.full(shape, np.min(mesh), dtype=np.float64)
    weights_y = _zoom_weight_matrix(mesh.shape[0], box_size)
    weights_x = _zoom_weight_matrix(mesh.shape[1], box_size)
    result = (weights_y @ mesh) @ weights_x.T
    result = result[: shape[0], : shape[1]]
    return np.clip(result, mesh.min(), mesh.max())


class SourceDetector:
    """Finds bright dots (stars) in an image using the DAOStarFinder math."""

    def __init__(
        self,
        fwhm: float | None = None,
        threshold_sigma: float | None = None,
        keep_close_pairs: bool = False,
    ) -> None:
        """Set up the star finder.

        Parameters
        ----------
        fwhm : `float`, optional
            How wide a typical star is expected to be across the middle,
            measured in pixels. `SOURCE_DETECTOR_KERNEL_FWHM_PX` if omitted.
        threshold_sigma : `float`, optional
            How bright a dot needs to be before it is believed to be a star.
            This is measured as a multiple of the background noise.
            `STAR_FINDER_THRESHOLD_SIGMA` (5 times the noise) if omitted. The
            declaration lives with the star-profile fit, which uses the same
            finder setting.
        keep_close_pairs : `bool`, optional
            If True, the finder keeps stars as close as
            `VIEWING_SEPARATION_KERNEL_WIDTHS` kernel widths, and merging
            duplicates uses half that distance, so a faint companion of a
            bright star stays. For the viewer and star naming. The default
            (False) is the plate-solving list.
        """
        self.keep_close_pairs = keep_close_pairs
        self.fwhm = float(resolve(SOURCE_DETECTOR_KERNEL_FWHM_PX).value) if fwhm is None else fwhm
        self.threshold_sigma = (
            float(resolve(STAR_FINDER_THRESHOLD_SIGMA).value) if threshold_sigma is None else threshold_sigma
        )
        # The background noise (standard deviation of the sky pixels) of the
        # picture the last `detect` call searched, in the picture's units, or
        # `None` before any call. The expected position error of a star needs
        # it: a star's peak over this noise is its signal-to-noise ratio.
        self.last_background_noise: float | None = None
        # The picture the last `detect` call searched, with its background
        # removed. `detect_bright_wide_sources` looks at it again.
        self._last_background_subtracted: np.ndarray | None = None
        # What the point-source test did to the last list `find_unique_stars`
        # returned (a `PointSourceReport`), or `None` when the test did not
        # run. It is typed `object` because the test lives in the processing
        # layer above this one.
        self.last_point_source_report: object | None = None

    @property
    def last_background_subtracted(self) -> np.ndarray | None:
        """Give the last picture `detect` searched, background removed.

        Returns
        -------
        picture : `numpy.ndarray` or `None`
            The picture, or `None` before any call.
        """
        return self._last_background_subtracted

    def detect(
        self,
        data: np.ndarray,
        mask: np.ndarray | None = None,
        with_radius: bool = True,
        close_pairs: bool | None = None,
    ) -> list[dict[str, Any]]:
        """Find the stars in the given picture.

        Parameters
        ----------
        data : `numpy.ndarray`
            The actual pixels of the picture. If it's a color image (3D),
            it is squashed into black and white (2D) first.
        mask : `numpy.ndarray`, optional
            An optional list of bad pixels that should be ignored.
        with_radius : `bool`, optional
            If True (the default), measure each star's ``radius_px``. Pass
            False when the caller never reads it (the FWHM measurement),
            which skips one pixel-walk per star.
        close_pairs : `bool`, optional
            Whether to keep close pairs for this search (see
            ``keep_close_pairs``). `None` follows ``keep_close_pairs``.

        Returns
        -------
        sources : `list` [`dict`]
            A list of the stars found, sorted from brightest to dimmest.
            Each star has coordinates (xcentroid, ycentroid) and a
            brightness value (flux), plus ``radius_px`` when
            ``with_radius`` is True.
        """
        # Ensure data is 2D for DAOStarFinder
        data = collapse_to_2d(data)

        # 1. Estimate background. Prefer a locally-varying 2D map over a
        # single global scalar: a flat global median/std leaves smoothly
        # extended structure (nebulosity, gradients) sitting above the
        # detection threshold as if it were source flux. Falls back to
        # the previous global-scalar approach on images too small for a
        # meaningful box grid (see _BACKGROUND_2D_MIN_BOXES_PER_AXIS).
        box_size = int(
            np.clip(
                min(data.shape) * resolve(_BACKGROUND_2D_BOX_FRACTION).value,
                resolve(_BACKGROUND_2D_BOX_MIN_PX).value,
                resolve(_BACKGROUND_2D_BOX_MAX_PX).value,
            )
        )
        background_map: np.ndarray | float
        if min(data.shape) >= box_size * resolve(_BACKGROUND_2D_MIN_BOXES_PER_AXIS).value:
            try:
                bkg = Background2D(
                    data,
                    box_size=box_size,
                    mask=mask,
                    sigma_clip=SigmaClip(sigma=3.0),
                    bkg_estimator=MedianBackground(),
                )
                background_map = background_map_from_mesh(bkg.background_mesh, box_size, data.shape)
                if background_map is None:
                    background_map = bkg.background
                std = bkg.background_rms_median
                logger.debug("Source detection: 2D background (box=%spx), median_rms=%.2f", box_size, std)
            except DATA_ERRORS as e:
                logger.warning("Background2D failed, falling back to global scalar: %s", e)
                background_map = None
        else:
            background_map = None

        if background_map is None:
            # 1b. Global-scalar fallback, from a random subsample on large
            # images (see _BACKGROUND_STATS_SUBSAMPLE_MIN_PIXELS).
            stats_data, stats_mask = data, mask
            if data.size >= _BACKGROUND_STATS_SUBSAMPLE_MIN_PIXELS:
                sample_indices = background_sample_indices(data.size)
                stats_data = data.ravel()[sample_indices]
                stats_mask = mask.ravel()[sample_indices] if mask is not None else None
            mean, median, std = sigma_clipped_stats(stats_data, sigma=3.0, mask=stats_mask)
            background_map = median
            logger.debug(
                "Source detection: global background, mean=%.2f, median=%.2f, std=%.2f", mean, median, std
            )

        self.last_background_noise = float(std)
        self._last_background_subtracted = data - background_map

        # 2. Find the sources. roundness_range is tightened from
        # DAOStarFinder's full (-1.0, 1.0) default to reject elongated
        # nebular filament structure that the background subtraction
        # alone doesn't catch -- real stars are round, filaments aren't.
        # The finder itself is shared with the frame measurement
        # (`pipelines/shared/star_finding.py`), which leaves the range open.
        # 3. Detect sources (subtract the background estimate for SNR).
        detected = find_sources_above_background(
            data - background_map,
            noise=std,
            expected_fwhm_px=self.fwhm,
            threshold_sigma=self.threshold_sigma,
            roundness_range=resolve(SOURCE_DETECTOR_ROUNDNESS_RANGE).value,
            mask=mask,
            min_separation=(
                float(resolve(VIEWING_SEPARATION_KERNEL_WIDTHS).value) * self.fwhm
                if (self.keep_close_pairs if close_pairs is None else close_pairs)
                else None
            ),
        )
        if with_radius:
            self.measure_radii(data, detected)
        return detected

    def measure_radii(self, data: np.ndarray, sources: list[dict[str, Any]]) -> None:
        """Measure each star's ``radius_px``, as `detect` does when asked.

        Parameters
        ----------
        data : `numpy.ndarray`
            The picture the stars were found in (2D, background not removed).
        sources : `list` [`dict`]
            The stars. Each gets a ``radius_px`` entry.
        """
        for source in sources:
            source["radius_px"] = measure_star_radius_px(
                data,
                float(source.get("x_centroid", source.get("xcentroid"))),
                float(source.get("y_centroid", source.get("ycentroid"))),
            )

    def detect_bright_wide_sources(
        self, data: np.ndarray, found: list[dict[str, Any]], with_radius: bool = True
    ) -> list[dict[str, Any]]:
        """Find the bright sources that are too wide for the frame's kernel.

        Call it right after `detect`, with the same picture and the sources
        `detect` returned. It looks again at `WIDE_SOURCE_KERNEL_FACTOR` times
        the kernel width, with the same background, noise, threshold,
        sharpness window and roundness window. It keeps a source only when its
        peak reaches `WIDE_SOURCE_MINIMUM_PEAK_FRACTION` of the picture's
        brightest pixel, and when no source in `found` lies within the wider
        kernel width of it (a bright star's own wings are not a second star).

        Parameters
        ----------
        data : `numpy.ndarray`
            The picture `detect` searched.
        found : `list` [`dict`]
            What `detect` returned for it.
        with_radius : `bool`, optional
            Whether to measure each source's ``radius_px``, as `detect` does.

        Returns
        -------
        sources : `list` [`dict`]
            The extra sources, brightest first, in the finder's format. Empty
            when `detect` has not run or the picture has no finite pixel.
        """
        wide = self.wide_sources_away_from(self.bright_wide_candidates(data), found)
        if with_radius and wide:
            self.measure_radii(collapse_to_2d(data), wide)
        return wide

    def bright_wide_candidates(self, data: np.ndarray) -> list[dict[str, Any]]:
        """Look for the bright wide sources, before comparing them with a list.

        The first half of `detect_bright_wide_sources`: the second look at the
        wider kernel, keeping the sources bright enough. A caller with two
        lists of the same search (close pairs kept, and not) looks once and
        compares the result with each list (`wide_sources_away_from`).

        Parameters
        ----------
        data : `numpy.ndarray`
            The picture `detect` searched.

        Returns
        -------
        candidates : `list` [`dict`]
            The bright sources the wider kernel finds, brightest first. Empty
            when `detect` has not run or the picture has no finite pixel.
        """
        subtracted = self._last_background_subtracted
        if subtracted is None or self.last_background_noise is None:
            return []
        data = collapse_to_2d(data)
        if not np.isfinite(data).any():
            return []
        wide_fwhm = float(resolve(WIDE_SOURCE_KERNEL_FACTOR).value) * self.fwhm
        peak_limit = float(resolve(WIDE_SOURCE_MINIMUM_PEAK_FRACTION).value) * float(np.nanmax(data))
        wide = find_sources_above_background(
            subtracted,
            noise=self.last_background_noise,
            expected_fwhm_px=wide_fwhm,
            threshold_sigma=self.threshold_sigma,
            roundness_range=resolve(SOURCE_DETECTOR_ROUNDNESS_RANGE).value,
        )
        return [source for source in wide if float(source["peak"]) >= peak_limit]

    def wide_sources_away_from(
        self, candidates: list[dict[str, Any]], found: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Keep the wide candidates with no found source near them.

        The second half of `detect_bright_wide_sources`.

        Parameters
        ----------
        candidates : `list` [`dict`]
            What `bright_wide_candidates` returned.
        found : `list` [`dict`]
            What `detect` returned.

        Returns
        -------
        wide : `list` [`dict`]
            Copies of the candidates with no source of ``found`` within the
            wider kernel width, brightest first.
        """
        if not candidates or not found:
            return [dict(source) for source in candidates]
        from scipy.spatial import cKDTree

        wide_fwhm = float(resolve(WIDE_SOURCE_KERNEL_FACTOR).value) * self.fwhm
        known_positions = [
            (
                float(s.get("x_centroid", s.get("xcentroid"))),
                float(s.get("y_centroid", s.get("ycentroid"))),
            )
            for s in found
        ]
        tree = cKDTree(known_positions)
        return [
            dict(source)
            for source in candidates
            if tree.query((float(source["x_centroid"]), float(source["y_centroid"])))[0] >= wide_fwhm
        ]

    def deduplicate(
        self,
        sources: list[dict[str, Any]],
        separation_px: float | None = None,
        close_pairs: bool | None = None,
    ) -> list[dict[str, Any]]:
        """Combine overlapping dots into a single star.

        Two detections closer than the merge distance are one star reported
        twice. The merged star keeps the position of its brightest detection,
        and their brightnesses are added together. The finder already keeps
        separate stars 2.5 kernel widths apart, so the default distance of
        one kernel width merges no separate stars.

        Parameters
        ----------
        sources : `list` [`dict`]
            The list of stars found in the previous step.
        separation_px : `float`, optional
            How close two dots need to be (in pixels) before they are assumed
            to actually just be one star. `SOURCE_DETECTOR_MERGE_KERNEL_WIDTHS`
            kernel widths if omitted.
        close_pairs : `bool`, optional
            Whether the list keeps close pairs, which halves the default
            distance (see ``keep_close_pairs``). `None` follows
            ``keep_close_pairs``.

        Returns
        -------
        unique_stars : `list` [`dict`]
            The cleaned up list of stars. Every entry is a new dictionary, so
            moving a star here never moves it in ``sources``.
        """
        if not sources:
            return []

        from scipy.spatial import cKDTree

        # Extract coordinates into numpy array
        coords = np.array(
            [
                (
                    s.get("x_centroid", s.get("xcentroid")),
                    s.get("y_centroid", s.get("ycentroid")),
                )
                for s in sources
            ],
            dtype=float,
        )

        if separation_px is None:
            separation_px = float(resolve(SOURCE_DETECTOR_MERGE_KERNEL_WIDTHS).value) * self.fwhm
            if self.keep_close_pairs if close_pairs is None else close_pairs:
                # Half the finder's closest allowed spacing, so no kept pair
                # merges; only a star reported twice does.
                separation_px = min(
                    separation_px, 0.5 * float(resolve(VIEWING_SEPARATION_KERNEL_WIDTHS).value) * self.fwhm
                )
        tree = cKDTree(coords)
        visited = np.zeros(len(sources), dtype=bool)
        unique_stars = []

        for idx in range(len(sources)):
            if visited[idx]:
                continue

            # Query all neighbors within separation_px, excluding any
            # detection already claimed by an earlier group -- otherwise a
            # detection near two different group centers could be merged
            # into both groups and double-counted.
            neighbor_indices = [
                i for i in tree.query_ball_point(coords[idx], r=separation_px) if not visited[i]
            ]
            visited[neighbor_indices] = True
            group = [sources[i] for i in neighbor_indices]

            if len(group) == 1:
                # A copy, so changing a unique star never changes the entry
                # in the caller's list of everything found.
                unique_stars.append(group[0].copy())
            else:
                # The merged star sits where its brightest detection is, not
                # at the average: an average of two separate stars is a point
                # between them where there is no star.
                all_flux = [s.get("flux", 0.0) for s in group]
                merged = group[int(np.argmax(all_flux))].copy()
                merged["flux"] = float(np.sum(all_flux))
                # Says how many reports became this star, for a caller that
                # shows merged stars (the viewer's detection overlay).
                merged["merged_detection_count"] = len(group)
                unique_stars.append(merged)

        return unique_stars
