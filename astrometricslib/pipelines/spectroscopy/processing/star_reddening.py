"""Purpose: Find a star's catalog reddening, to record beside its type.

Description: The spectroscopy pipeline classifies the observed spectrum; it
does not remove reddening. When Gaia gives the star's colour excess E(B-V),
the pipeline records it beside the measured type, for comparison only. This
module connects a `StellarObject` to a `ReddeningDriver`.

Only a Gaia DR3 source id can look the value up, so the module first reads
that id from the star with `catalog_star_identity.gaia_dr3_source_id_of`. A
star identified from SIMBAD carries the id taken from SIMBAD's list of names;
a star identified from Gaia carries it in its id and name. A star with no
Gaia id (the brightest stars are not in Gaia DR3) gets no reddening record.
"""

import logging
from collections.abc import Callable, Iterable

from astrometricslib._internal.drivers.interfaces.reddening_driver import ReddeningDriver, ReddeningEstimate
from astrometricslib.foundation.errors import ExternalServiceError
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.shared.catalog_star_identity import gaia_dr3_source_id_of

logger = logging.getLogger(__name__)

__all__ = ["look_up_star_reddening", "prefetch_star_reddening"]


def prefetch_star_reddening(stars: Iterable[StellarObject], driver: ReddeningDriver) -> bool:
    """Ask the driver for the reddening of many stars in one go.

    Parameters
    ----------
    stars : `Iterable` [`StellarObject`]
        The stars the run will look up. Stars with no Gaia id are left out.
    driver : `ReddeningDriver`
        The reddening source.

    Returns
    -------
    succeeded : `bool`
        `False` when the catalog could not be reached. The failure is logged
        with its reason and never stops the pipeline; the later lookups then
        answer at once without the catalog.
    """
    gaia_source_ids = {
        gaia_source_id for star in stars if (gaia_source_id := gaia_dr3_source_id_of(star)) is not None
    }
    if not gaia_source_ids:
        return True
    try:
        driver.prefetch_reddening(gaia_source_ids)
    except ExternalServiceError as failure:
        logger.warning("No reddening for this run: the catalog batch lookup failed (%s).", failure)
        return False
    return True


def look_up_star_reddening(
    star: StellarObject,
    driver: ReddeningDriver,
    on_failure: Callable[[ExternalServiceError], None] | None = None,
) -> ReddeningEstimate | None:
    """Ask the driver for a star's colour excess E(B-V).

    Parameters
    ----------
    star : `StellarObject`
        The star to look up.
    driver : `ReddeningDriver`
        The reddening source.
    on_failure : `Callable`, optional
        Called with the error when the catalog could not be reached, so the
        caller can count the failed lookups.

    Returns
    -------
    estimate : `ReddeningEstimate` or `None`
        The catalog's value, or `None` when the star has no Gaia id, the
        catalog has no value for it, or the catalog could not be reached. A
        failed lookup is logged with its reason (at the debug level, one
        warning for the run is written elsewhere) and never stops the
        pipeline.
    """
    gaia_source_id = gaia_dr3_source_id_of(star)
    if gaia_source_id is None:
        return None
    try:
        return driver.get_reddening(gaia_source_id)
    except ExternalServiceError as failure:
        # One warning for the run is enough: the driver warns when a query
        # fails, `prefetch_star_reddening` when the batch fails, and the run's
        # quality notice counts the stars left without it.
        logger.debug("No reddening for %s: the catalog lookup failed (%s).", star.name or star.id, failure)
        if on_failure is not None:
            on_failure(failure)
        return None
