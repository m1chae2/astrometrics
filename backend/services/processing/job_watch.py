"""Purpose: Notice each job that starts or ends, from the library's job list.

Description: The job list is one table that every program shares: this
backend, the AI tools and scripts all record their jobs in it. `JobWatch`
reads it and tells the apps which jobs run, and once of each job that ended.
It is the only place that notices a job's end, whoever started the job.
"""

import os
import threading
from datetime import UTC, datetime
from typing import Any

from backend.services.processing.job_history_service import job_reply

__all__ = ["JobWatch"]

_ENDED = ("completed", "failed", "cancelled")
"""The states of a job that is over."""

_NEWEST_JOBS = 10
"""How many of the newest jobs are read to find one that ran only between two
looks, which are 2 s apart. More than that many do not start in that time."""


class JobWatch:
    """Tell the apps what runs and what ended.

    Parameters
    ----------
    astrometrics : `astrometricslib.Astrometrics`
        The library with the job list.
    system_state : `AstrometricsService`
        Sends the running jobs and each end to the apps.
    """

    def __init__(self, astrometrics: Any, system_state: Any) -> None:
        """Keep the two. Jobs that ended before now are old news."""
        self._astrometrics = astrometrics
        self._system_state = system_state
        self._lock = threading.Lock()
        self._running_ids: set[str] = set()
        self._told_ids: set[str] = set()
        self._since = datetime.now(UTC)
        self._file_state: tuple[Any, ...] | None = None

    def look(self) -> None:
        """Read the job list and tell what is new.

        It runs every 2 s, and at once when the backend starts or ends a job
        of its own.
        """
        with self._lock:
            # Taken before the reads, so a change during them is read again.
            file_state = self._read_file_state()
            running = self._astrometrics.jobs.query(active=True).items
            running_ids = {job.id for job in running}
            gone = [self._astrometrics.jobs.get(job_id) for job_id in self._running_ids - running_ids]
            if file_state != self._file_state:
                gone += self._astrometrics.jobs.query(limit=_NEWEST_JOBS).items
            self._file_state = file_state
            self._running_ids = running_ids
            # A job can be in both reads.
            ended = {job.id: job for job in gone if job is not None and self._is_news(job)}
            self._told_ids.update(ended)
            self._system_state.update_processing_jobs([job_reply(job, full=False) for job in running])
            for job in ended.values():
                self._system_state.announce_job_ended(job_reply(job, full=True))

    def _is_news(self, job: Any) -> bool:
        """Tell whether a job has ended and nobody was told yet.

        Returns
        -------
        is_news : `bool`
            True for one that ended since this watch began.
        """
        # A job that wrote nothing for an hour is not listed as running, but it
        # has not ended.
        if job.status not in _ENDED or job.id in self._told_ids:
            return False
        ended_at = job.completed_at or job.updated_at
        return ended_at is not None and ended_at >= self._since

    def _read_file_state(self) -> tuple[Any, ...]:
        """Give a value that changes when the job list is written.

        Returns
        -------
        state : `tuple`
            The size and time of the database and of its write-ahead file.
        """
        path = str(self._astrometrics.config.get_logs_db_path())
        found = []
        for name in (path, f"{path}-wal"):
            try:
                status = os.stat(name)
            except OSError:
                found.append(None)
            else:
                found.append((status.st_mtime_ns, status.st_size))
        return tuple(found)
