"""Purpose: Hold what is seen at once in a new picture of a spectrum.

Description: The result of `processing.spectroscopy.check_frame`. Plain
numbers about one frame; nothing is judged and nothing is stored.
"""

from pydantic import BaseModel


class SpectralFrameCheck(BaseModel):
    """How the brightest spectrum of one frame came out.

    Parameters
    ----------
    brightness_percent : `float` or `None`
        The brightest part of the spectrum, in percent of the camera's limit.
        The star's own dot is not counted: it may be too bright.
    width_px : `float` or `None`
        How wide the spectrum is across its length, as the full width at half
        maximum in pixels.
    drift_px : `float` or `None`
        How far the star has moved since the first frame of the session that
        shows it, in pixels. `None` when there is no such frame.
    """

    brightness_percent: float | None = None
    width_px: float | None = None
    drift_px: float | None = None
