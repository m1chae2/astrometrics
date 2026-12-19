"""Purpose: Hold where each star sits in a spectral image during one run.

Description: A spectral image shows each star as a bright dot (the zero order)
with a streak (the spectrum) beside it. Before any spectrum is read, the run
has to find each dot, name it, and remember where it is. Those facts are only
needed while the run lasts, so they are kept in small private records here
and never written onto a star record. The library's star records hold only
what we measured and what the catalogs say (the sky position, the catalog
values and the spectra).

`SpectralPlacement` is one dot of the spectral image. `ReferenceStar` is one
star of the direct image that a dot can be matched to: its sky position and
its pixel position in the direct image's stack (from the stack's detection
table). A run keeps its placements in a dict by star id (see
`placements_by_id`).
"""

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np
from astropy.time import Time

from astrometricslib.models.catalog_values import _sky_at_epoch
from astrometricslib.models.stellar_source import StellarObject

__all__ = [
    "CENTRAL_SOURCE",
    "PLACED_SOURCE",
    "SEED_SOURCE",
    "TARGET_SOURCE",
    "ReferenceStar",
    "SpectralPlacement",
    "is_unnamed_placement",
    "placements_by_id",
    "reference_star_from_record",
]

PLACED_SOURCE = "placed"
"""A dot found by putting a catalog star through the sky map."""

SEED_SOURCE = "seed"
"""A bright dot found in the spectral image itself."""

CENTRAL_SOURCE = "central"
"""The star at the center of a frame with no sky map."""

TARGET_SOURCE = "target"
"""The place of the stack's target, found from its catalog position."""

_UNNAMED_PREFIX = "Star_"
# A placeholder id such as ``Star_12`` marks a dot no catalog star was matched
# to yet, as the unresolved-id rule of the star recording step does.


@dataclass
class SpectralPlacement:
    """One dot of a spectral image and where it sits.

    Attributes
    ----------
    star_id : `str`
        The id of the star the dot belongs to, or a placeholder
        ``Star_<number>`` while no catalog star is matched to it.
    x, y : `float`
        The center of the zero order, in the spectral image's pixels, counted
        from 0.
    position_source : `str`
        ``"placed"`` (a catalog star put through the sky map), ``"seed"`` (a
        bright dot of the spectral image), ``"central"`` (the star at the
        center of a frame with no sky map) or ``"target"`` (the stack's
        target, from its catalog position).
    trail_signal_to_noise : `float` or `None`
        A quick estimate of how strong the star's trail is, made before the
        full extraction. `None` until it is made.
    radius_px : `float` or `None`
        How big the dot looks, as a radius in pixels, for drawing a circle.
    flux : `float` or `None`
        The light of the zero order over the sky level. Stars are put in
        order of it, and two stars are compared by it when no better
        brightness is known.
    peak : `float` or `None`
        The brightest pixel of the zero order over the sky level. A
        saturated zero order shows its flat top here.
    signal_to_noise : `float` or `None`
        The zero order's light over its noise.
    brightness : `float` or `None`
        The star's calibrated brightness from its photometry (its mean flux),
        when the star has one. It is used before `flux` to compare stars.
    right_ascension, declination : `float` or `None`
        The sky position of the dot through the spectral image's sky map, in
        degrees. Set for a dot with no catalog name, so a strong spectrum of
        it can be stored under a position-based id.
    """

    star_id: str
    x: float
    y: float
    position_source: str
    trail_signal_to_noise: float | None = None
    radius_px: float | None = None
    flux: float | None = None
    peak: float | None = None
    signal_to_noise: float | None = None
    brightness: float | None = None
    right_ascension: float | None = None
    declination: float | None = None

    @property
    def position(self) -> tuple[float, float]:
        """Give the dot's center.

        Returns
        -------
        position : `tuple` [`float`, `float`]
            ``(x, y)`` in the spectral image's pixels.
        """
        return self.x, self.y

    @property
    def label(self) -> str:
        """Give the name a log line uses for the dot.

        Returns
        -------
        label : `str`
            The star id, or ``(x, y)`` in pixels when the dot has no id or
            only a placeholder one.
        """
        if not self.star_id or self.star_id.startswith(_UNNAMED_PREFIX):
            return f"({self.x:.1f}, {self.y:.1f})"
        return self.star_id


@dataclass
class ReferenceStar:
    """One star of the direct image that a spectral dot can be matched to.

    Attributes
    ----------
    star_id : `str`
        The star's id in the library.
    name : `str`
        The star's name.
    right_ascension, declination : `float`
        Where we measured the star, in ICRS degrees (the star's ``sky``).
    magnitude : `float` or `None`
        The star's catalog magnitude, used to put brighter stars first. `None`
        when it has none.
    x, y : `float` or `None`
        Where the star was detected in the direct image's stack, in that
        stack's pixels counted from 0 (the stack's ``detections`` table).
        `None` when the star was not detected there.
    """

    star_id: str
    name: str
    right_ascension: float
    declination: float
    magnitude: float | None = None
    x: float | None = None
    y: float | None = None


def is_unnamed_placement(placement: SpectralPlacement) -> bool:
    """Say whether no catalog star is matched to a dot yet.

    Parameters
    ----------
    placement : `SpectralPlacement`
        The dot.

    Returns
    -------
    is_unnamed : `bool`
        `True` while the star id is a ``Star_<number>`` placeholder.
    """
    return placement.star_id.startswith(_UNNAMED_PREFIX)


def placements_by_id(placements: Iterable[SpectralPlacement]) -> dict[str, SpectralPlacement]:
    """Index a run's placements by star id.

    Parameters
    ----------
    placements : `Iterable` [`SpectralPlacement`]
        The run's placements.

    Returns
    -------
    by_id : `dict` [`str`, `SpectralPlacement`]
        The placements by star id. When two share an id the later one wins.
    """
    return {placement.star_id: placement for placement in placements}


def reference_star_from_record(
    star: StellarObject, x: float | None = None, y: float | None = None, epoch: Time | None = None
) -> ReferenceStar | None:
    """Make a reference star from a library star record.

    The position is the star's ``sky`` (our own measurement). A star with no
    ``sky`` uses its catalog position, moved to `epoch` when one is given.

    Parameters
    ----------
    star : `StellarObject`
        The star record.
    x, y : `float`, optional
        Where the star was detected in the direct image's stack.
    epoch : `astropy.time.Time`, optional
        The date to move a catalog position to, such as the stack's
        mid-exposure time.

    Returns
    -------
    reference : `ReferenceStar` or `None`
        The reference star, or `None` when the star has no position.
    """
    sky = star.sky
    if sky is None and star.catalog is not None:
        sky = star.catalog.sky if epoch is None else _sky_at_epoch(star.catalog.sky, epoch)
    if sky is None:
        return None
    icrs = sky.icrs
    right_ascension, declination = float(icrs.ra.deg), float(icrs.dec.deg)
    if not (np.isfinite(right_ascension) and np.isfinite(declination)):
        return None
    magnitude = None if star.catalog is None else star.catalog.mag
    return ReferenceStar(
        star_id=star.id,
        name=star.name,
        right_ascension=right_ascension,
        declination=declination,
        magnitude=None if magnitude is None else float(magnitude),
        x=x,
        y=y,
    )
