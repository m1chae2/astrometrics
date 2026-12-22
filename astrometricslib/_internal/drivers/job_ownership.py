"""Purpose: Say which jobs own results, and which old jobs may be deleted.

Description: A job owns results when a current result names it:

* a stack (``stacks.job_id``) and the saved summary of each stage made on it
  (``quality_json``: ``provenanceActivityId`` of stacking, astrometry,
  photometry, spectroscopy and the asteroid search);
* a light-curve point (``photometry_measurements.job_id``), and a star's
  light-curve record and its quality entries;
* a spectrum (``spectra.generated_by_job_id``), its record and its quality
  entries;
* a star's measured position (``sky_job_id``) and catalog match
  (``catalog.job_id``).

`find_expired_jobs` gives the old jobs that own nothing and have no child job
that does. The job that made a stack's picture, in the same outer job as the
stack, is kept with it, so the stack keeps that picture's warnings. Old quality
measurements are history and do not count.

This module only reads. The library database is opened read-only.
"""

import logging
import sqlite3
from pathlib import Path

from astrometricslib.foundation.jobs.models import ProcessingJob
from astrometricslib.foundation.jobs.store import JobStore, read_job_parents, read_picture_jobs

__all__ = ["find_expired_jobs", "find_kept_jobs", "owning_job_ids"]

logger = logging.getLogger(__name__)

_OWNER_QUERIES = (
    "SELECT DISTINCT job_id FROM stacks",
    "SELECT job_id FROM photometry_measurements",
    "SELECT generated_by_job_id FROM spectra",
    "SELECT json_extract(result_json, '$.job_id') FROM spectra",
    "SELECT json_extract(entry.value, '$.job_id') FROM spectra, "
    "json_each(spectra.result_json, '$.quality') AS entry WHERE entry.type = 'object'",
    "SELECT json_extract(data_json, '$.sky_job_id') FROM stellar_objects",
    "SELECT json_extract(data_json, '$.catalog.job_id') FROM stellar_objects",
    "SELECT json_extract(data_json, '$.photometry.job_id') FROM stellar_objects",
    "SELECT json_extract(entry.value, '$.job_id') FROM stellar_objects, "
    "json_each(stellar_objects.data_json, '$.photometry.quality') AS entry WHERE entry.type = 'object'",
    "SELECT json_extract(summary.value, '$.provenanceActivityId') FROM stacks, "
    "json_each(stacks.quality_json) AS summary WHERE summary.type = 'object'",
)
"""Each query gives one column of job ids that current results name."""


def owning_job_ids(library_database: str) -> set[str] | None:
    """Give the ids of the jobs that current results name.

    Parameters
    ----------
    library_database : `str`
        The library database file.

    Returns
    -------
    job_ids : `set` [`str`] or `None`
        The ids, or `None` when the library cannot be read, so nothing is
        known about which jobs own results.
    """
    if not Path(library_database).is_file():
        return None
    try:
        connection = sqlite3.connect(
            f"{Path(library_database).resolve().as_uri()}?mode=ro", uri=True, timeout=30.0
        )
        try:
            return {row[0] for query in _OWNER_QUERIES for row in connection.execute(query) if row[0]}
        finally:
            connection.close()
    except sqlite3.Error, OSError:
        logger.warning("Could not read which jobs own results in %s.", library_database, exc_info=True)
        return None


def find_kept_jobs(logs_database: str, library_database: str) -> set[str] | None:
    """Find the jobs that must stay, because a current result needs them.

    Parameters
    ----------
    logs_database : `str`
        The logs database, which holds the job list.
    library_database : `str`
        The library database.

    Returns
    -------
    job_ids : `set` [`str`] or `None`
        The jobs that own results, those that made the picture of a stack,
        and every job these were made in. `None` when either database cannot
        be read.
    """
    owners = owning_job_ids(library_database)
    if owners is None:
        return None
    try:
        parents = read_job_parents(logs_database)
        pictures = read_picture_jobs(logs_database)
    except sqlite3.Error, OSError:
        logger.warning("Could not read the job list.", exc_info=True)
        return None
    kept: set[str] = set()
    made_pictures = [picture for owner in owners for picture in pictures.get(owner, [])]
    for owner in (*owners, *made_pictures):
        job_id: str | None = owner
        while job_id and job_id not in kept:
            kept.add(job_id)
            job_id = parents.get(job_id)
    return kept


def find_expired_jobs(job_store: JobStore, days: int = 7) -> list[ProcessingJob]:
    """Find the old jobs that may be deleted.

    Parameters
    ----------
    job_store : `JobStore`
        The job list. The library database is read from the same folder.
    days : `int`, optional
        A job this many days old or older may be deleted. Defaults to 7.

    Returns
    -------
    jobs : `list` [`ProcessingJob`]
        The old jobs that own no results, made no picture of a stack that is
        kept, and have no child job that does either.
        Child jobs are included. Empty when the library cannot be read.
    """
    kept = find_kept_jobs(job_store.db_path, str(Path(job_store.db_path).with_name("astrometrics.db")))
    if kept is None:
        return []
    return [job for job in job_store.get_jobs_older_than(days) if job.id not in kept]
