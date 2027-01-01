"""Writes on each run's summary which job made it and from which stack.

`record_pipeline_run` is the one call that `pipelines/pipeline_base.py` and
`pipelines/stacking/stage.py` make after building a run's quality summary.
The job id it writes ties the numbers of a run to its job. The upstream id
lets a later reader see whether a result was made for the stack it sits on.
"""

import hashlib
from typing import Any

from astrometricslib.models.quality.quality_summary import PipelineQualitySummaryBase


def stacked_image_entity_id(target_id: str, stacked_image_path: str) -> str:
    """Compute the id that names one stacked image.

    Keyed by the target and the stacked image's own path, not by the
    stacking run's job id, so any later pipeline (astrometry,
    spectroscopy, asteroid detection) can recompute the same id from the
    stack's ``stacked_image`` alone, without needing to have remembered
    which job produced it.

    Parameters
    ----------
    target_id : `str`
        The target the stacked image belongs to.
    stacked_image_path : `str`
        The stacked image's file path.

    Returns
    -------
    entity_id : `str`
        The stacked image's id.
    """
    digest = hashlib.sha256(stacked_image_path.encode()).hexdigest()[:12]
    return f"entity:stack-image:{target_id}:{digest}"


def note_stacked_image_upstream(
    options: dict[str, Any], target_id: str, stacked_image_path: str | None
) -> None:
    """Note a stacked image as one run's upstream input, in place.

    A small shared helper for the astrometry/spectroscopy/asteroid-detection
    runners, each of which resolves its own input from a target's already
    stacked image before dispatching to `run_pipeline`. Does nothing when
    `stacked_image_path` is falsy, so a runner can call this unconditionally.

    Parameters
    ----------
    options : `dict`
        The `PipelineRequest.options` dict being built -- mutated in
        place with `upstream_entity_id`.
    target_id : `str`
        The target the stacked image belongs to.
    stacked_image_path : `str` or `None`
        The stacked image's path, or `None`/empty if there is none.
    """
    if not stacked_image_path:
        return
    options["upstream_entity_id"] = stacked_image_entity_id(target_id, stacked_image_path)


def record_pipeline_run(
    *,
    summary: PipelineQualitySummaryBase,
    job_id: str | None,
    upstream_entity_id: str | None = None,
) -> None:
    """Write a run's job id and input on its summary.

    Does nothing when `job_id` is `None`: no job row exists then (the job
    store could not be written).

    Parameters
    ----------
    summary : `PipelineQualitySummaryBase`
        This run's quality summary. Its `provenance_activity_id` and
        `upstream_entity_id` are set in place.
    job_id : `str` or `None`
        The run's job id, from `registered_job`.
    upstream_entity_id : `str`, optional
        The id of the stacked image the run read, as
        `stacked_image_entity_id` gives it.
    """
    if job_id is None:
        return
    summary.provenance_activity_id = job_id
    summary.upstream_entity_id = upstream_entity_id
