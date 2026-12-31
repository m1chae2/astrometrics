"""Purpose: Say what a job is in plain words, and whether the apps list it.

Description: The desktop app and the phone app show the same jobs, so the
words and the choice of what to list are made here, once. A job list holds the
user's own work: no test runs, and an automatic download or suggestion run
only when it failed. A failure is told in one plain sentence, and it leaves
the list once the same work has succeeded. No program text (a path, an
exception name, a command) reaches a screen; the job's log keeps the details.
"""

import re
from typing import Any

from backend.services.processing.job_kinds import is_identification_job

__all__ = [
    "AUTOMATIC_KEY",
    "FROM_TELESCOPE_KEY",
    "belongs_in_list",
    "failure_sentence",
    "job_label",
    "plain_message",
    "same_work",
    "was_done_since",
]

AUTOMATIC_KEY = "automatic"
"""Set in a job's ``output_metrics`` when the app started it by itself."""

FROM_TELESCOPE_KEY = "from_telescope"
"""Set in an ingestion job's ``input_metrics`` when it copies from the
telescope computer, so it is called a download and not an import."""

_TEST_JOB_TYPES = frozenset({"diagnostics"})
"""Job types that only look or try something out. They are never listed."""

_SUGGESTION_SUBJECT = "suggestions"
"""The ``target_id`` of the library's own suggestion runs, of job type
``planning``."""

_LOG_DOWNLOAD_SUBJECT = "logs"
"""The ``target_id`` of a download of the guide and Ekos logs."""

_CATALOG_SUBJECT = "deep_catalog"
"""The ``target_id`` of a download of the star catalog, of job type
``planning``."""

#: For each job type: its name, and what did not happen when it failed.
_WORDS: dict[str, tuple[str, str]] = {
    "analysis": ("Analysis", "The analysis did not finish"),
    "capture": ("Capture", "The picture was not taken"),
    "diagnostics": ("Check", "The check did not finish"),
    "equipment": ("Equipment update", "The equipment was not updated"),
    "frames": ("Frame changes", "The frames were not changed"),
    "ingestion": ("Import", "The pictures were not added"),
    "observation_run": ("Observation", "The observation did not finish"),
    "planning": ("Planning", "The plan was not made"),
    "preview": ("Preview picture", "The preview picture was not made"),
    "quality": ("Frame measurement", "The pictures were not measured"),
    "reindex": ("Library reindex", "The library was not reindexed"),
    "remote_sync": ("Download", "The pictures were not downloaded"),
    "stacking": ("Stacking", "The stack was not made"),
    "star": ("Star update", "The star was not updated"),
    "target": ("Target update", "The target was not updated"),
}

_DOWNLOAD_TYPES = frozenset({"remote_sync", "ingestion"})

#: Longest message of a job that is shown as it is, in characters.
_LONGEST_SENTENCE = 160

#: What only a program writes: paths, brackets, quoted values, exception and
#: type names, commands and file names.
_PROGRAM_TEXT = re.compile(
    r"[\\_{}\[\]<>=|`]|::|/\S*/|(?:^|\s)/\S|(?<!\w)'[^']*'(?!\w)|\"[^\"]*\"|\w\(\)|\(char \d+\)|"
    r"\b\w+(?:Error|Exception)\b|\b(?:Traceback|errno|NoneType|dtype|stderr|stdout|argv|rsync|ssh)\b|"
    r"\b(?:float|u?int)\d+\b|\.(?:fits?|py|log|db|json|toml|seq|ssf)\b"
)

#: The clearest signs of program text, blanked from the message of a job that
#: did not fail.
_TRACE_TEXT = re.compile(r"Traceback|\[Errno|\b\w+(?:Error|Exception):|(?:^|\s)/\w+/\S")

#: Reasons that can be told from a failure's own words.
_REASONS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), reason)
    for pattern, reason in (
        (r"no space left|disk quota", "the disk is full"),
        (r"unable to allocate|out of memory|memoryerror", "the computer ran out of memory"),
        (r"no remote target folder", "the telescope computer has no folder for this target"),
        (r"no such file or directory|filenotfound", "a file is missing"),
        (r"library is in use|in use by another|another program", "another program is using the library"),
        (r"program running this job ended|backend restarted", "the app was closed while it ran"),
    )
)

_UNREACHABLE = re.compile(
    r"unreachable|not reachable|could not be reached|cannot reach|connection|timed out|no route to host|"
    r"resolve hostname|\bssh\b|rsync",
    re.IGNORECASE,
)


def _from_telescope(job: Any) -> bool:
    """Say whether an ingestion job copies from the telescope computer.

    Returns
    -------
    from_telescope : `bool`
        Whether the job was marked so.
    """
    return bool((job.input_metrics or {}).get(FROM_TELESCOPE_KEY))


def _words_of(job: Any) -> tuple[str, str]:
    """Give a job's name and what did not happen when it failed.

    Returns
    -------
    name, not_done : `tuple` [`str`, `str`]
        A job type without words of its own gets its type as its name.
    """
    if job.job_type == "ingestion" and _from_telescope(job):
        return _WORDS["remote_sync"]
    if job.job_type == "remote_sync" and job.target_id == _LOG_DOWNLOAD_SUBJECT:
        return "Download", "The telescope's logs were not downloaded"
    if job.job_type == "planning" and job.target_id == _CATALOG_SUBJECT:
        return "Catalog download", "The catalog was not downloaded"
    name = job.job_type.replace("_", " ").capitalize()
    return _WORDS.get(job.job_type, (name, f"{name} did not finish"))


def job_label(job: Any) -> str:
    """Give the word the apps show for a job's kind.

    Parameters
    ----------
    job : `JobSummary`
        The library's job.

    Returns
    -------
    label : `str`
        Such as ``"Download"`` or ``"Stacking"``.
    """
    return _words_of(job)[0]


def failure_sentence(job_type: str, message: str | None, not_done: str | None = None) -> str:
    """Tell a failure in one plain sentence.

    A failure's own words are kept when they are one plain sentence. Else the
    sentence says what did not happen, with the reason when it can be told.

    Parameters
    ----------
    job_type : `str`
        The kind of job that failed.
    message : `str` or `None`
        The failure in the program's words.
    not_done : `str`, optional
        What did not happen. Taken from the job type when left out.

    Returns
    -------
    sentence : `str`
        One sentence without program text.
    """
    text = (message or "").strip()
    first = re.split(r"(?<=[.!?])\s+(?=[A-Z])|\n", text, maxsplit=1)[0].strip()
    if (
        first
        and len(first) <= _LONGEST_SENTENCE
        and (first[0].isupper() or first[0].isdigit())
        and not _PROGRAM_TEXT.search(first)
    ):
        return first
    fallback = not_done or _WORDS.get(job_type, ("", "The work did not finish"))[1]
    reasons = [reason for pattern, reason in _REASONS if pattern.search(text)]
    if job_type in _DOWNLOAD_TYPES and not reasons and _UNREACHABLE.search(text):
        reasons = ["the telescope computer could not be reached"]
    return f"{fallback}: {reasons[0]}." if reasons else f"{fallback}."


def plain_message(job: Any) -> str:
    """Give the message of a job as a screen may show it.

    Parameters
    ----------
    job : `JobSummary`
        The library's job.

    Returns
    -------
    message : `str`
        One plain sentence for a failed job. Another job's message, or
        nothing when it holds program text.
    """
    if job.status == "failed":
        return failure_sentence(job.job_type, job.message, _words_of(job)[1])
    message = job.message or ""
    return "" if _TRACE_TEXT.search(message) else message


def belongs_in_list(job: Any) -> bool:
    """Say whether a job is the user's own work, or one that needs a look.

    Parameters
    ----------
    job : `JobSummary`
        The library's job.

    Returns
    -------
    belongs : `bool`
        `False` for a test run, and for a download or suggestion run the app
        started by itself, unless it failed.
    """
    if job.job_type in _TEST_JOB_TYPES:
        return False
    by_itself = bool((job.output_metrics or {}).get(AUTOMATIC_KEY)) or (
        job.job_type == "planning" and job.target_id == _SUGGESTION_SUBJECT
    )
    return job.status == "failed" or not by_itself


def same_work(job: Any) -> tuple[tuple[str, str | None, bool], frozenset[str]]:
    """Describe what a job was asked to do, to match a failure with a success.

    Parameters
    ----------
    job : `JobSummary`
        The library's job.

    Returns
    -------
    work : `tuple`
        The family of work, its target and whether it names the stars of a
        stack.
    parts : `frozenset` [`str`]
        The steps of an analysis or the kinds of a stack. For a completed
        analysis, the steps that ran. Empty when the job did not record them.
    """
    metrics = job.input_metrics or {}
    steps = metrics.get("steps") or {}
    if job.job_type == "analysis":
        ran = steps.get("run") if job.status == "completed" and steps.get("finished") else None
        parts = ran if ran is not None else steps.get("requested")
    else:
        parts = metrics.get("stackKinds") or metrics.get("stack_kinds")
    family = "download" if job.job_type in _DOWNLOAD_TYPES else job.job_type
    return (family, job.target_id, is_identification_job(job)), frozenset(parts or ())


def was_done_since(failed: Any, completed: list[Any]) -> bool:
    """Say whether the work of a failed job has succeeded since.

    Parameters
    ----------
    failed : `JobSummary`
        The failed job.
    completed : `list` [`JobSummary`]
        Completed jobs.

    Returns
    -------
    was_done : `bool`
        `True` when a completed job did the same work later.
    """
    work, parts = same_work(failed)
    for job in completed:
        other, done = same_work(job)
        if other != work or job.created_at is None or failed.created_at is None:
            continue
        if job.created_at > failed.created_at and (not done or parts <= done):
            return True
    return False
