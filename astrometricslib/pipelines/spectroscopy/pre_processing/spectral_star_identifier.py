"""Give a spectral session's reference frame the zero-order finder.

The batch runs name the stars of a session once, from its first frame, and
follow those stars through the other frames. For a spectral session that
frame is dispersed, so the star finder of the astrometry pipeline (which
judges a dot by its shape) is the wrong tool. This identifier is the
astrometry pipeline's own `StarIdentifier` with one change: it lists the
bright zero orders of the frame (see `find_zero_order_seeds`) where the
finder would list stars. The sky map and the catalog naming that follow are
unchanged.
"""

import numpy as np

from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib.pipelines.astrometry.processing.star_identifier import StarIdentifier
from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import (
    find_zero_order_seeds_in_plane,
)
from astrometricslib.utilities.spectroscopy_models import SpectroscopyConfig


class SpectralStarIdentifier(StarIdentifier):
    """A star identifier that lists bright zero orders, not finder stars."""

    def __init__(self, configuration: SpectroscopyConfig, *, drivers: Drivers | None = None) -> None:
        """Set up the tools.

        Parameters
        ----------
        configuration : `SpectroscopyConfig`
            The camera and grating settings, for the direction of the
            streaks.
        drivers : `Drivers`, optional
            The plate solver and SIMBAD driver to use. Any left out is the
            built-in one.
        """
        super().__init__(drivers=drivers)
        self._spectroscopy_configuration = configuration

    def detect_stars(self, data: np.ndarray, is_color_frame: bool = False) -> tuple[list[dict], list[dict]]:
        """List the bright zero orders of a spectral frame.

        Parameters
        ----------
        data : `numpy.ndarray`
            The frame, collapsed to 2-D when it was a color image.
        is_color_frame : `bool`, optional
            Not used. A zero order has no debayering problem to avoid.

        Returns
        -------
        sources : `list` [`dict`]
            One row for each zero order, brightest first, with the keys of a
            finder row (``xcentroid``, ``ycentroid``, ``flux``, ``peak``).
        unique_sources : `list` [`dict`]
            The same list: the dots are already one for each star.
        """
        seeds = find_zero_order_seeds_in_plane(
            np.nan_to_num(np.asarray(data, dtype=np.float64)), self._spectroscopy_configuration
        )
        sources = [dict(seed.star_data) for seed in seeds]
        return sources, sources
