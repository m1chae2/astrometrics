"""What `visualization.find_stars` lists for each star.

`StarDetection` is one star the astrometry run's star finder reported, with
its position, brightness and, when the point-source test ran, how likely it
is to be a point source (`PointSourceScore`). Every number is a plain Python
float, int, bool or list, so it can be sent to the app as it is.
"""

from pydantic import BaseModel

__all__ = ["PointSourceScore", "StarDetection"]


class PointSourceScore(BaseModel):
    """How likely one detection is to be a point source, and what the fit gave.

    Parameters
    ----------
    probability : `float` or `None`
        The probability that the detection is a point source (a star), from 0
        to 1, with a prior of 0.5. Detections below 0.05 are left out of the
        star list, so a listed detection has at least that. It is 0.5 when the
        detection could not be tested (``status`` says why). `None` when not
        set. One status is the exception to the floor: a detection that a
        bright catalog star sits on stays listed however low this is.
    qfit : `float` or `None`
        The fit residual of the image's own star shape, relative to the flux
        (photutils' ``qfit``). A star is small; an extended source is large.
        `None` when the detection was not fitted.
    cfit : `float` or `None`
        The residual of the central pixel, relative to the flux (photutils'
        ``cfit``). `None` when the detection was not fitted.
    snr : `float` or `None`
        The signal-to-noise ratio in an aperture, with the background and noise
        read from a ring around the detection. `None` when not measured.
    status : `str`
        ``"tested"``, ``"saturated"`` (a saturated star is not tested),
        ``"untested"`` (the image had too few clean stars, or the fit failed)
        or ``"kept_bright_star"`` (the test called the image extended, but a
        catalog star too bright to be missed sits on it, so it is listed; its
        scores stay as a note).
    """

    probability: float | None = None
    qfit: float | None = None
    cfit: float | None = None
    snr: float | None = None
    status: str = "tested"


class StarDetection(BaseModel):
    """One star the star finder reported.

    Parameters
    ----------
    x, y : `float`
        The star's position in 1-based pixels (as in FITS and DS9): the
        center of the first pixel is (1, 1). Same convention as
        `StarProfileMeasurement`.
    flux : `float`
        The finder's brightness for the star, in image units. For a merged
        star it is the sum of the reports that were merged.
    merged : `bool`
        `True` when two or more reports of one star were merged into this
        detection. The position is that of the brightest report.
    point_source : `PointSourceScore` or `None`
        The point-source scores. `None` when the test did not run on this
        search (a color frame, or a caller that asked for the raw finder).
    """

    x: float
    y: float
    flux: float
    merged: bool = False
    point_source: PointSourceScore | None = None
