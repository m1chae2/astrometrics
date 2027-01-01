"""Purpose: Download the star tiles around a target before they are needed.

Description: Naming the stars of a stack needs the Gaia stars of that part of
the sky. They are kept on this computer in tiles, and a missing tile is
downloaded during the run. When a target gets its sky position,
`start_tile_download` fetches its missing tiles in the background, so a later
run needs no connection. A tile already on disk is not asked for again.

A failed download is not an error. The next run downloads what is missing.
Each download is one try of each Gaia service, whatever an earlier download or
run in this process met.
"""

import logging
import math
import sqlite3
import threading
from typing import Any

from astrometricslib.foundation.errors import AstrometricsError
from astrometricslib.foundation.offline import network_is_offline

logger = logging.getLogger(__name__)

__all__ = ["download_tiles_around", "start_tile_download"]

# One download runs at a time. Several targets added together (the panels of
# a mosaic) wait for each other, so the Gaia service gets one request at once.
_one_download = threading.Lock()


def download_tiles_around(config: Any, target_id: str, ra_deg: float, dec_deg: float) -> None:
    """Download the missing star tiles of one camera field.

    The circle around the position reaches the corners of the default
    configuration's image.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings, which name the default configuration.
    target_id : `str`
        The target, for the log.
    ra_deg, dec_deg : `float`
        The target's position, in degrees.
    """
    from astrometricslib._internal.drivers.default_configuration import default_configuration
    from astrometricslib.pipelines.astrometry.processing.gaia_tile_queries import (
        reset_gaia_query_statistics,
    )
    from astrometricslib.pipelines.astrometry.utilities.catalog_seeding import seed_field_tiles

    # A failure an earlier download met in this process must not stop this one.
    reset_gaia_query_statistics()
    try:
        equipment = default_configuration(config)
        if equipment is None:
            logger.info("[%s] Star tiles not downloaded early: no default equipment is set.", target_id)
            return
        radius_deg = math.hypot(equipment.fov_width_deg, equipment.fov_height_deg) / 2
        with _one_download:
            star_count = seed_field_tiles(ra_deg, dec_deg, radius_deg, None)
        logger.info("[%s] The star tiles around the target are ready (%s stars).", target_id, star_count)
    except (AstrometricsError, sqlite3.Error, OSError, ValueError) as problem:
        logger.info(
            "[%s] Star tiles not downloaded early, so the next run fetches them: %s", target_id, problem
        )


def start_tile_download(config: Any, target: Any) -> bool:
    """Start downloading a target's star tiles, and return at once.

    Parameters
    ----------
    config : `AppConfiguration`
        The settings.
    target : `Target`
        The target.

    Returns
    -------
    started : `bool`
        `False` when the target has no position or this launch is offline.
    """
    if target.sky is None or network_is_offline():
        return False
    threading.Thread(
        target=download_tiles_around,
        args=(config, target.id, float(target.sky.ra.deg), float(target.sky.dec.deg)),
        name="star-tile-download",
        daemon=True,
    ).start()
    return True
