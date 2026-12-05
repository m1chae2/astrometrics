"""Purpose: Tell a stack's star-naming job from other jobs.

Description: The star-naming job of a stack is recorded as an ``analysis``
job, so its job type does not set it apart. Its log file name does: it starts
with a fixed prefix. This module holds that prefix and the one rule that reads
it, so the analysis orchestrator (which writes the log name) and the job
history service (which labels jobs for the app) share one source of truth.
"""

import os
from typing import Any

__all__ = ["STACK_IDENTIFICATION_LOG_PREFIX", "is_identification_job"]

STACK_IDENTIFICATION_LOG_PREFIX = "stack_astrometry_"
"""The job log file of a stack's star identification starts with this, so the
analysis result reader and the duplicate check can tell it from an analysis."""


def is_identification_job(job: Any) -> bool:
    """Say whether a job record is a stack's star identification.

    Parameters
    ----------
    job : `ProcessingJob`
        A job record.

    Returns
    -------
    is_identification : `bool`
        True when its log file name starts with the identification prefix.
    """
    log_file = getattr(job, "log_file_path", None) or ""
    return os.path.basename(log_file).startswith(STACK_IDENTIFICATION_LOG_PREFIX)
