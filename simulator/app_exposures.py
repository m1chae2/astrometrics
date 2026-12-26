"""Purpose: Say whether the app took an exposure of the simulated camera.

Description: Ekos, the app and the focus tools all use the camera, and INDI
does not say which of them started an exposure. The app records a job for
every run in which it takes pictures itself (``capture``, or
``observation_run`` when it runs a night without Ekos), so an exposure is the
app's when it began while such a job ran. When Ekos runs the night, the
app's job ends once the plan is sent, and Ekos saves its own pictures. Its
other exposures, such as those for alignment, belong to nobody's pictures, as
on a real telescope.
"""

from collections.abc import Callable
from datetime import UTC, datetime

#: The jobs during which the app exposes the camera itself.
EXPOSING_JOB_TYPES = ("capture", "observation_run")
#: How many of the newest jobs of each type are looked at.
JOB_COUNT = 5
#: Seconds allowed between the job's times and the camera file's.
SLACK_SECONDS = 2.0


def _epoch(text: str | None) -> float | None:
    """Read a job's time.

    Returns
    -------
    seconds : `float` or `None`
        Seconds since the epoch. A time with no zone is UTC.
    """
    if not text:
        return None
    moment = datetime.fromisoformat(text)
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).timestamp()


def app_was_exposing(call: Callable[[str, dict], object], started: float) -> bool:
    """Say whether the app was taking pictures when an exposure began.

    Parameters
    ----------
    call : `~collections.abc.Callable`
        Calls one of the backend's methods with its parameters.
    started : `float`
        When the exposure began, in seconds since the epoch.

    Returns
    -------
    exposing : `bool`
        `True` when a job of `EXPOSING_JOB_TYPES` ran at that time. `False`
        also when the backend does not answer, because the app then takes
        nothing.
    """
    for job_type in EXPOSING_JOB_TYPES:
        try:
            reply = call("jobs:query", {"job_type": job_type, "limit": JOB_COUNT})
            jobs = reply["jobs"] or []
        except OSError, RuntimeError, ValueError, KeyError, TypeError:
            return False
        for job in jobs:
            created = _epoch(job.get("created_at"))
            ended = _epoch(job.get("completed_at"))
            if created is None or started < created - SLACK_SECONDS:
                continue
            if (ended is None and job.get("is_active")) or (
                ended is not None and started <= ended + SLACK_SECONDS
            ):
                return True
    return False
