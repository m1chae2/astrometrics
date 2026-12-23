"""Saves a batch of spectroscopy results.

The spectroscopy runner reconciles its stars and saves them into the shared
catalog right before it hands them back.
"""

import logging
from typing import Any

from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.shared.star_recording import (
    StarIdentificationBreakdown,
    merge_spectroscopy_stellar_object,
    record_pipeline_stars,
)

logger = logging.getLogger(__name__)


def record_spectroscopy_stars(
    stellar_objects: list[StellarObject],
    *,
    catalog_access: Any,
    target_id: str,
    remove_stale: bool = True,
) -> tuple[list[StellarObject], StarIdentificationBreakdown | None]:
    """Reconcile and save one batch of spectroscopy results.

    Runs `record_pipeline_stars` (target-id tagging, unresolved-star
    dropping, position-only/identified-star reconciliation, and the
    catalog merge/save of the stars with a spectrum), then removes the
    stack's spectrum records that this run did not write.

    Parameters
    ----------
    stellar_objects : `list` [`StellarObject`]
        The stars this run extracted spectra for, each with its spectrum.
    catalog_access : `Any`
        Provides catalog reads and the merge/record call.
    target_id : `str`
        The target these stars belong to.
    remove_stale : `bool`, optional
        Whether to remove the stack's earlier spectrum records that this run
        did not write. Pass `False` for a run capped to the brightest stars,
        which did not look at the others.

    Returns
    -------
    stellar_objects : `list` [`StellarObject`]
        The run's stars, tagged and reconciled; only those with a spectrum
        were saved.
    breakdown : `StarIdentificationBreakdown` or `None`
        The drop step's counts (see `record_pipeline_stars`).
    """
    stellar_objects, breakdown = record_pipeline_stars(
        stellar_objects,
        catalog_access=catalog_access,
        target_id=target_id,
        merge_function=merge_spectroscopy_stellar_object,
        pipeline_name="spectroscopy",
        measured_only=True,
    )
    # The save above finished, so the stack's earlier spectra of stars this
    # run did not extract are out of date; a failed save raised before here.
    removed_count = catalog_access.remove_stale_spectra(stellar_objects) if remove_stale else 0
    if removed_count:
        logger.info(
            "[%s] Removed %s earlier spectrum records of stars this run did not extract; "
            "their spectrum files were kept.",
            target_id,
            removed_count,
        )
    return stellar_objects, breakdown
