"""Purpose: Give test libraries the frames and stacks that stars need.

Description: A light-curve row belongs to a frame of the library
and a spectrum to a spectral stack. A test that saves a star with a light
curve or a spectrum therefore needs a target with frames and a spectral stack
in its throwaway library (`seed_measurement_targets`), and the star's rows
must name those frames (`seeded_light_curve`, `star_with_measurements`).
"""

from collections.abc import Sequence

import astropy.units as u
import numpy as np
from astropy.coordinates import SkyCoord
from astropy.time import Time
from astropy.timeseries import TimeSeries

from astrometricslib._internal.drivers.library_tables import TargetStore
from astrometricslib.models.light_curve import build_light_curve
from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.models.target import FrameRecord, StackConfigurationResult, Target

FRAMES_PER_TARGET = 40
"""Frames of each seeded target: as many as the longest test light curve has
points (the period searches and the injection check use 40)."""


def frame_path(target_id: str, index: int) -> str:
    """Give the path of the seeded frame of a target.

    Parameters
    ----------
    target_id : `str`
        The target's id.
    index : `int`
        The frame's position.

    Returns
    -------
    path : `str`
        The frame's path.
    """
    return f"/frames/{target_id}/light_{index}.fits"


def seed_measurement_targets(database_path: str, target_ids: Sequence[str] = ("M 13",)) -> None:
    """Save targets with frames, an imaging stack and a spectral stack.

    Parameters
    ----------
    database_path : `str`
        The library database file.
    target_ids : `Sequence` [`str`], optional
        The targets to save.
    """
    targets = [
        Target(
            id=target_id,
            common_name=target_id,
            ra="16h 41m 41s",
            dec="+36d 27m 36s",
            major_axis_arcmin=1.0,
            frames=[
                FrameRecord(
                    path=frame_path(target_id, index),
                    exposure_s=60.0,
                    timestamp=1_700_000_000.0 + index,
                    camera="cam",
                )
                for index in range(FRAMES_PER_TARGET)
            ],
            stacks=[
                StackConfigurationResult(
                    configuration_key="cam@405mm", filter="L", stacked_image="/s/l.fits"
                ),
                StackConfigurationResult(
                    configuration_key="cam@405mm", filter="Star Analyzer 200", stacked_image="/s/spec.fits"
                ),
            ],
        )
        for target_id in target_ids
    ]
    TargetStore(database_path).save(targets)


def put_stars(catalog_access: object, stars: Sequence[StellarObject]) -> None:
    """Save some stars through the catalog.

    Parameters
    ----------
    catalog_access : `CatalogAccess`
        The catalog to put the stars in.
    stars : `Sequence` [`StellarObject`]
        The stars. A star with a light curve needs the frames of
        `seed_measurement_targets`: build it with `star_with_measurements`.
    """
    catalog_access.put(list(stars), "stellar_catalog", {})


def seeded_light_curve(
    target_id: str = "M 13", point_count: int = 3, *, first_jd: float = 2460000.5, base_flux: float = 1000.0
) -> TimeSeries:
    """Build a light curve on the first seeded frames of a target.

    Parameters
    ----------
    target_id : `str`, optional
        The target whose seeded frames the rows are on.
    point_count : `int`, optional
        The number of rows, at most `FRAMES_PER_TARGET`.
    first_jd : `float`, optional
        BJD_TDB of the first row; each later row is 1 day later.
    base_flux : `float`, optional
        The flux of the first row in ADU per second; each later row is 1
        ADU per second brighter.

    Returns
    -------
    light_curve : `astropy.timeseries.TimeSeries`
        The table, one row for each of the first ``point_count`` frames.
    """
    frames = {
        "exposure_s": [60.0] * point_count,
        "nonlinear": [False] * point_count,
        "frame_path": [frame_path(target_id, index) for index in range(point_count)],
        "target_id": [target_id] * point_count,
        "session_id": ["night-1"] * point_count,
        "configuration_id": ["cam@405mm"] * point_count,
        "filter": ["L"] * point_count,
        "channel": [""] * point_count,
        "job_id": ["job-1"] * point_count,
    }
    meta = {
        "time_basis": "BJD_TDB",
        "time_site": "test site",
        "saturation_level_adu": 65535.0,
        "nonlinear_level_adu": 60000.0,
    }
    return build_light_curve(
        Time(first_jd + np.arange(point_count, dtype=float), format="jd", scale="tdb"),
        meta,
        frames,
        flux=base_flux + np.arange(point_count, dtype=float),
        flux_err=np.full(point_count, 3.0),
        normalized_flux=np.ones(point_count),
        normalized_flux_err=np.full(point_count, 0.003),
        detrended_flux=np.ones(point_count),
        detrended_flux_err=np.full(point_count, 0.003),
        airmass=np.full(point_count, 1.2),
        saturated=np.zeros(point_count, dtype=bool),
    )


def star_with_measurements(
    star_id: str,
    target_id: str = "M 13",
    *,
    point_count: int = 0,
    ra_deg: float = 250.4,
    dec_deg: float = 36.46,
) -> StellarObject:
    """Build a star with a position and, when asked, a seeded light curve.

    Parameters
    ----------
    star_id : `str`
        The star's id (also its name).
    target_id : `str`, optional
        The target the star belongs to.
    point_count : `int`, optional
        Rows of the light curve on the target's seeded frames; none when 0.
    ra_deg, dec_deg : `float`, optional
        The position we measured, in degrees.

    Returns
    -------
    star : `StellarObject`
        The star.
    """
    star = StellarObject(
        id=star_id,
        name=star_id,
        target_ids=[target_id],
        sky=SkyCoord(ra_deg * u.deg, dec_deg * u.deg),
        sky_job_id="job-astrometry",
    )
    if point_count:
        star.light_curve = seeded_light_curve(target_id, point_count)
    return star
