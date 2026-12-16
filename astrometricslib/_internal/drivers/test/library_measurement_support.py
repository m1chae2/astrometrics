"""Purpose: Give test libraries the frames and stacks that stars need.

Description: In storage layout version 3 a light-curve point belongs to a
frame of the library and a spectrum to a spectral stack. A test that saves a
star with a light curve or a spectrum therefore needs a target with frames and
a spectral stack in its throwaway library (`seed_measurement_targets`) and its
stars need to name them (`name_measurements`).
"""

from collections.abc import Sequence

from astrometricslib._internal.drivers.library_tables import (
    LightCurveFrame,
    StackReference,
    TargetStore,
    attach_light_curve_frames,
    attach_spectrum_stack,
)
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
    """Name the measurements of some stars, then save them through the catalog.

    Parameters
    ----------
    catalog_access : `CatalogAccess`
        The catalog to put the stars in.
    stars : `Sequence` [`StellarObject`]
        The stars.
    """
    for star in stars:
        name_measurements(star)
    catalog_access.put(list(stars), "stellar_catalog", {})


def name_measurements(star: StellarObject, target_id: str | None = None) -> StellarObject:
    """Name the frames of a star's light-curve points, and give them BJD times.

    The points go to the first seeded frames of the star's last target (or
    ``target_id``). A point list with no ``time_bjd_tdb`` gets one. A spectrum
    goes to that target's seeded spectral stack.

    Parameters
    ----------
    star : `StellarObject`
        The star. Changed in place.
    target_id : `str`, optional
        The target whose frames the points are on.

    Returns
    -------
    star : `StellarObject`
        The same star.
    """
    owner = target_id or (star.target_ids[-1] if star.target_ids else "M 13")
    spectroscopy = star.spectroscopy
    if spectroscopy is not None and spectroscopy != type(spectroscopy)():
        attach_spectrum_stack(star, StackReference(owner, "cam@405mm", "Star Analyzer 200"))
    photometry = star.photometry
    if photometry is None:
        return star
    point_count = max(len(photometry.timestamps), len(photometry.fluxes), len(photometry.magnitudes))
    if not point_count:
        return star
    if not photometry.time_bjd_tdb:
        photometry.time_bjd_tdb = [2460000.5 + index for index in range(point_count)]
    attach_light_curve_frames(
        star, [LightCurveFrame(frame_path=frame_path(owner, index)) for index in range(point_count)]
    )
    return star
