"""The stars found in one image.

Every number is a plain Python float, int, bool or list. Pixel positions are
1-based, as in FITS and DS9.
"""

from typing import Literal

from pydantic import BaseModel

from astrometricslib.models.quality.detections import StarDetection

__all__ = [
    "FoundStars",
]


class FoundStars(BaseModel):
    """The stars one of the library's star finders found in one image.

    Parameters
    ----------
    finder : {``"astrometry"``, ``"daofind"``}
        Which finder searched: the astrometry run's finder (a sky map that
        follows the image, merged double reports, a color image searched on
        a smaller averaged copy) or the plain DAOStarFinder on one sky level.
    sky_level : `float` or `None`
        The one sky level subtracted before a ``"daofind"`` search, in image
        units. `None` for ``"astrometry"``, which subtracts a sky map.
    noise : `float`
        The sky noise the threshold was set from, in image units, on the
        plane that was searched.
    kernel_fwhm_px : `float`
        The star width, in pixels of the searched plane, that sized the
        finder's star-shaped template. It is a setting of the search, not a
        measured star width.
    threshold_sigma : `float`
        How many noise levels above the sky a star had to stand.
    binned_on_color : `bool`
        `True` when the astrometry finder searched an averaged, smaller copy
        of a color image. Positions are given back in full image pixels.
    debayered : `bool`
        `True` when a raw color mosaic was first turned into a color image
        of 2 by 2 super-pixels. Positions are given back in the raw frame's
        pixels.
    star_width_px : `float` or `None`
        Only for the ``"astrometry"`` search of one saved file: the star width
        measured on the image, in pixels, put on the library's one star-width
        scale. It sizes the photometry circle. `None` when no star could be
        measured, or for another search.
    star_width_estimator : `str` or `None`
        The `StarWidthEstimator` that measured ``star_width_px``: ``"stack
        Gaussian"`` for a stack of two or more frames, else ``"frame
        Gaussian, brightest stars"``. `None` with no width.
    aperture_radius_px : `float` or `None`
        Only for the ``"astrometry"`` search of one saved file: the radius, in
        image pixels, of the circle photometry measures each star in, sized
        from ``star_width_px``. `None` for another search.
    stars : `list` [`StarDetection`]
        The stars, brightest first. ``x`` and ``y`` are 1-based pixels (as
        in FITS and DS9), as in `visualization.measure_star`. Each has
        a ``point_source`` score when the point-source test ran.
        ``flux`` is the finder's own brightness: the sum of the
        sky-subtracted pixel values inside the template's footprint (a
        circle about 1.5 template widths across), in image units, on the
        searched plane. It is not the star's total light. For a merged star it
        is the sum of the merged reports, and ``merged`` is `True`.
    star_count : `int`
        The number of stars (the length of ``stars``).
    """

    finder: Literal["astrometry", "daofind"]
    sky_level: float | None
    noise: float
    kernel_fwhm_px: float
    threshold_sigma: float
    binned_on_color: bool = False
    debayered: bool = False
    star_width_px: float | None = None
    star_width_estimator: str | None = None
    aperture_radius_px: float | None = None
    stars: list[StarDetection]
    star_count: int
