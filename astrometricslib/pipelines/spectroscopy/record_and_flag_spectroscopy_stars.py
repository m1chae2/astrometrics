"""Saves a batch of spectroscopy results and flags any shaky ones.

The spectroscopy runner needs the same two steps right before it hands its
stars back: reconcile and save them into the shared catalog, then flag which
ones shouldn't be trusted as-is. Keeping both steps here means a caller
cannot do one without the other.
"""

from collections.abc import Iterable
from typing import Any

from astrometricslib.models.stellar_source import StellarObject
from astrometricslib.pipelines.shared.star_recording import (
    StarIdentificationBreakdown,
    merge_spectroscopy_stellar_object,
    record_pipeline_stars,
)
from astrometricslib.pipelines.spectroscopy.post_processing.assess_output_quality import (
    build_spectral_classification_concerns,
)
from astrometricslib.pipelines.spectroscopy.post_processing.spectrum_record import SpectrumRunRecord


def record_and_flag_spectroscopy_stars(
    stellar_objects: list[StellarObject],
    *,
    records: Iterable[SpectrumRunRecord],
    catalog_access: Any,
    target_id: str,
) -> tuple[list[StellarObject], StarIdentificationBreakdown | None, list[dict[str, object]]]:
    """Reconcile, save, and flag one batch of spectroscopy results.

    Runs `record_pipeline_stars` (target-id tagging, unresolved-star
    dropping, position-only/identified-star reconciliation, and the
    catalog merge/save of the stars with a spectrum), then builds
    spectral-classification concerns on the run's stars -- so every
    spectroscopy save path does the exact same steps in the exact same
    order, instead of each one hand-rolling its own subset.

    Parameters
    ----------
    stellar_objects : `list` [`StellarObject`]
        The stars this run extracted spectra for, each with its spectrum.
    records : `~collections.abc.Iterable` [`SpectrumRunRecord`]
        The run's finished spectra (`SpectroscopyPipeline.last_run_records`).
        The classification concerns are built from them.
    catalog_access : `Any`
        Provides catalog reads and the merge/record call.
    target_id : `str`
        The target these stars belong to.

    Returns
    -------
    stellar_objects : `list` [`StellarObject`]
        The run's stars, tagged and reconciled; only those with a spectrum
        were saved.
    breakdown : `StarIdentificationBreakdown` or `None`
        The drop step's counts (see `record_pipeline_stars`).
    concerns : `list` [`dict`]
        Any stars whose classification shouldn't be trusted as-is (see
        `build_spectral_classification_concerns`).
    """
    stellar_objects, breakdown = record_pipeline_stars(
        stellar_objects,
        catalog_access=catalog_access,
        target_id=target_id,
        merge_function=merge_spectroscopy_stellar_object,
        pipeline_name="spectroscopy",
        measured_only=True,
    )
    concerns = build_spectral_classification_concerns(records)
    return stellar_objects, breakdown, concerns
