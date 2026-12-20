"""Purpose: Decide whether an automatic lookup may ask SIMBAD over the network.

Description: The offline catalogs (the star-name catalogs Skiff, IAU, Hipparcos
and Bright Star, and OpenNGC) and the SIMBAD answers stored by earlier runs
name most stars and objects of a field. So an analysis asks SIMBAD live only
when the setting ``[Catalogs] ask_simbad_online`` is on, or when the offline
catalogs are not on the disk (a fresh install still names its stars).

When live lookups are off, the SIMBAD driver (``cached_simbad_driver``) reads
its stored answers, of any age, and answers a question it has nothing stored
for at once with `LiveLookupOffError`, so no run waits on the network.
Lookups the user asks for directly (resolving a typed name) do not use this
check.
"""

from astrometricslib._internal.drivers.local_catalogs.bright_star_names import get_bright_star_catalog
from astrometricslib._internal.drivers.local_catalogs.hipparcos_stars import get_hipparcos_catalog
from astrometricslib._internal.drivers.local_catalogs.iau_star_names import get_iau_star_names
from astrometricslib._internal.drivers.local_catalogs.openngc_objects import get_openngc_catalog
from astrometricslib._internal.drivers.local_catalogs.skiff_types import get_skiff_catalog
from astrometricslib.foundation.config import get_configuration
from astrometricslib.foundation.errors import AstrometricsError

LIVE_SIMBAD_OFF_SENTENCE = (
    "Live SIMBAD is off ([Catalogs] ask_simbad_online): names come from the offline catalogs, "
    "stored SIMBAD answers and Gaia."
)

# A catalog that cannot be read counts as not on the disk.
_UNREADABLE = (AstrometricsError, OSError, ValueError, ImportError)


def _is_readable(opener: object) -> bool:
    """Say whether an offline catalog can be opened.

    Parameters
    ----------
    opener : `Callable`
        The catalog's own opening function; called with no folder, so it
        reads the app's catalogs folder.

    Returns
    -------
    readable : `bool`
        `True` when the catalog is on the disk and opens.
    """
    try:
        return opener(None) is not None  # type: ignore[operator]
    except _UNREADABLE:
        return False


def live_simbad_is_off() -> bool:
    """Say whether automatic lookups must not ask SIMBAD over the network.

    Returns
    -------
    is_off : `bool`
        `True` when ``[Catalogs] ask_simbad_online`` is off and both the
        star-name catalogs (at least one of them) and OpenNGC are on the
        disk. `False` when the setting is on, or when either is missing, so
        SIMBAD is still asked and a fresh install can name its stars.
    """
    if get_configuration().get_ask_simbad_online():
        return False
    star_names = any(
        _is_readable(opener)
        for opener in (get_skiff_catalog, get_iau_star_names, get_hipparcos_catalog, get_bright_star_catalog)
    )
    return star_names and _is_readable(get_openngc_catalog)
