"""Running the spectroscopy pipeline on one image frame at a time.

Most spectroscopy processing reads a spectral stack, but some callers just
want to point at a single FITS file and get its spectrum. This finds the
bright zero orders of the frame (it names no star, because a star is named
only with a plate solution, and runs no star finder, because a zero order is
often saturated and flat-topped) and then runs the spectroscopy step, then
saves whatever stars it found a spectrum for.
"""

from typing import Any

from astrometricslib._internal.drivers.driver_set import Drivers
from astrometricslib.models.target import Target
from astrometricslib.pipelines.shared.frame_grouping import add_frame


def analyze_frame_spectroscopy(
    target: Target, path: str, limit: int | None = None, drivers: Drivers | None = None
) -> tuple[Any, list[Any]]:
    """Run spectroscopy analysis on a single frame in this target's context.

    Parameters
    ----------
    limit : `int`, optional
        A cap on how many stars get a spectrum, counted after the stars
        with no trail on the image and the stars with no catalog identity
        are left out. The candidates are the zero orders that
        `build_zero_order_context` finds and places; no star finder runs.
        `None` (the default) extracts every candidate that survives those
        filters; see `SpectroscopyPipeline.process`.

    Returns
    -------
    result : `tuple[Any, list[Any]]`
        A tuple ``(context, stellar_objects)`` of the astrometry
        pipeline context and the extracted stellar objects.
    """
    if not any(f.path == path for f in target.frames):
        add_frame(target, path)

    from astrometricslib._internal.drivers.catalog_access import CatalogAccess
    from astrometricslib._internal.drivers.image import AstrometricsImage
    from astrometricslib.foundation.config import get_configuration
    from astrometricslib.pipelines.spectroscopy.pipeline import (
        SpectroscopyPipeline,
    )
    from astrometricslib.pipelines.spectroscopy.pre_processing.atmospheric_refraction import (
        load_atmospheric_conditions,
    )
    from astrometricslib.pipelines.spectroscopy.pre_processing.zero_order_placement import (
        build_zero_order_context,
    )

    config = get_configuration()

    from astrometricslib.pipelines.shared.analysis_configuration import analyzed_camera_name
    from astrometricslib.utilities import ConfigLoader

    # The frame's own camera gives the settings, not the default configuration.
    spec_config = ConfigLoader.load_spectroscopy_config(
        app_config=config, camera_name=analyzed_camera_name(path, target)
    )
    context = build_zero_order_context(AstrometricsImage(path), spec_config)
    # The observatory site and the air's conditions let the pipeline correct
    # the wavelengths for atmospheric differential refraction.
    site = config.get_observatory_site()
    spectroscopy = SpectroscopyPipeline(
        spec_config,
        drivers=drivers,
        observatory_site=site,
        atmospheric_conditions=(
            load_atmospheric_conditions(config, site.elevation_m) if site is not None else None
        ),
    )
    stellar_objects = spectroscopy.process(context, limit=limit)

    for obj in stellar_objects:
        if target.id not in obj.target_ids:
            obj.target_ids.append(target.id)

    # Touches only the rows for this frame's own stars, gap-filling
    # their target_ids and spectrum onto whatever was already recorded
    # for that id rather than replacing the row outright -- a plain
    # get()-then-put() here would race a concurrent writer, and a
    # full-catalog replace would needlessly rewrite every other star.
    def _merge_frame_star(existing: Any | None, updated: Any) -> Any:
        if existing is None:
            return updated
        for target_id in updated.target_ids:
            if target_id not in existing.target_ids:
                existing.target_ids.append(target_id)
        existing.spectroscopy = updated.spectroscopy
        return existing

    # Only a star with a spectrum is saved (see `holds_measurements`).
    CatalogAccess(config).merge_and_record(
        "stellar_catalog", [obj for obj in stellar_objects if obj.has_spectra], _merge_frame_star
    )

    return context, stellar_objects
