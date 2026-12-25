"""Purpose: Write the two files that hand a night to Ekos.

Description: Ekos, the part of KStars that runs a telescope, reads a
*schedule* (``.esl``) that lists targets, and for each target a *sequence*
(``.esq``) that lists exposures. `write_plan` makes their text. It writes no
file and sends nothing.

The library's target id travels in the name of the sequence file, written as
hexadecimal digits, so that any id maps back exactly. The job name is the
target's name, because Ekos names the picture folders after it.

Each send has its own id. It names the folder of the plan files and a folder
inside the filter folder of the pictures. Ekos skips exposures whose files it
finds (its "remember job progress" option), so without that folder the
pictures of an earlier night would be counted against this plan.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from xml.sax.saxutils import escape, quoteattr, unescape

__all__ = [
    "SCHEDULE_NAME",
    "PlanExposure",
    "PlanTarget",
    "keep_jobs",
    "read_sequence",
    "send_of",
    "target_id_of",
    "write_plan",
]

SCHEDULE_NAME = "plan.esl"
"""The name of the schedule file in a send's folder."""

_SEQUENCE_PATTERN = re.compile(r"^\d+-t([0-9a-f]+)\.esq$")
"""The name of a sequence file: its place in the plan, and the target id."""

_JOB_PATTERN = re.compile(r"<Job>.*?</Job>\n", re.DOTALL)
"""One job of a schedule or a sequence that `write_plan` made."""


@dataclass(frozen=True)
class PlanExposure:
    """One row of exposures: a number of equal light frames."""

    filter_name: str | None
    exposure_s: float
    count: int
    delay_s: float = 0.0
    binning: int = 1


@dataclass(frozen=True)
class PlanTarget:
    """One target of the night, in the order it is to be taken.

    The position is for the equinox J2000. ``start_at`` and ``end_at`` are
    aware times. With an ``end_at`` Ekos repeats the sequence until that
    time, so give one only when more frames than planned are welcome.
    """

    target_id: str
    name: str
    ra_hours: float
    dec_deg: float
    exposures: Sequence[PlanExposure]
    minimum_altitude_deg: float | None = None
    start_at: datetime | None = None
    end_at: datetime | None = None


def _text(value: str) -> str:
    """Make a value safe to put inside an XML element.

    Returns
    -------
    text : `str`
        The value without control characters, with XML signs escaped.
    """
    return escape("".join(character for character in value if character.isprintable()))


def _job_name(name: str) -> str:
    """Make a target name that Ekos can also use as a folder name.

    Returns
    -------
    name : `str`
        The name without slashes or a leading dot.
    """
    cleaned = name.replace("/", "-").replace("\\", "-").strip().lstrip(".")
    return _text(cleaned or "target")


def _moment(value: datetime) -> str:
    """Write a time the way Ekos reads it.

    Returns
    -------
    text : `str`
        ISO 8601 in UTC, to the second.
    """
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _condition(at: datetime | None, otherwise: str) -> str:
    """Write one start or completion condition.

    Returns
    -------
    element : `str`
        The ``Condition`` element.
    """
    if at is None:
        return f"<Condition>{otherwise}</Condition>"
    return f"<Condition value={quoteattr(_moment(at))}>At</Condition>"


def _sequence(target: PlanTarget, send_id: str, pictures_path: str, frame_size_px: tuple[int, int]) -> str:
    """Write the sequence of one target.

    Returns
    -------
    text : `str`
        The ``.esq`` document.
    """
    width, height = frame_size_px
    jobs = "".join(
        f"<Job><Exposure>{row.exposure_s:g}</Exposure><Encoding>FITS</Encoding>"
        f"<Binning><X>{row.binning}</X><Y>{row.binning}</Y></Binning>\n"
        f"<Frame><X>0</X><Y>0</Y><W>{width}</W><H>{height}</H></Frame>"
        + (f"<Filter>{_text(row.filter_name)}</Filter>" if row.filter_name else "")
        + f"<Type>Light</Type><Count>{row.count}</Count><Delay>{row.delay_s:g}</Delay>\n"
        f"<PlaceholderFormat>/%t/%T/%F/{send_id}/%t_%T_%F_%e_%D</PlaceholderFormat>"
        f"<PlaceholderSuffix>3</PlaceholderSuffix>\n"
        f"<FITSDirectory>{_text(pictures_path)}</FITSDirectory><UploadMode>0</UploadMode></Job>\n"
        for row in target.exposures
    )
    return f"<?xml version='1.0' encoding='UTF-8'?>\n<SequenceQueue version='2.6'>\n{jobs}</SequenceQueue>\n"


def write_plan(
    targets: Sequence[PlanTarget],
    *,
    plans_path: str,
    send_id: str,
    profile: str,
    pictures_path: str,
    frame_size_px: tuple[int, int],
) -> dict[str, str]:
    """Write the schedule and the sequences of one send.

    Every target is tracked, aligned by plate solving and guided. A target
    that fails is given up after Ekos's own five tries and is not started
    again (error handling strategy 0), so the night goes on with the next.

    Parameters
    ----------
    targets : `~collections.abc.Sequence` [`PlanTarget`]
        The targets, in order.
    plans_path : `str`
        The folder for plan files on the telescope computer.
    send_id : `str`
        The id of this send, made of letters, digits, ``_`` and ``-``.
    profile : `str`
        The Ekos equipment profile to run with.
    pictures_path : `str`
        The folder on the telescope computer that pictures are saved under.
    frame_size_px : `tuple` [`int`, `int`]
        The width and height of the camera's sensor.

    Returns
    -------
    files : `dict` [`str`, `str`]
        The text of each file by its path. The schedule is the last.
    """
    folder = PurePosixPath(plans_path) / send_id
    files: dict[str, str] = {}
    jobs = []
    for order, target in enumerate(targets):
        path = str(folder / f"{order:03d}-t{target.target_id.encode().hex()}.esq")
        files[path] = _sequence(target, send_id, pictures_path, frame_size_px)
        limit = (
            ""
            if target.minimum_altitude_deg is None
            else f"<Constraint value='{target.minimum_altitude_deg:g}'>MinimumAltitude</Constraint>"
        )
        jobs.append(
            f"<Job>\n<Name>{_job_name(target.name)}</Name><Priority>10</Priority>\n"
            f"<Coordinates><J2000RA>{target.ra_hours:.6f}</J2000RA>"
            f"<J2000DE>{target.dec_deg:.6f}</J2000DE></Coordinates><PositionAngle>0</PositionAngle>\n"
            f"<Sequence>{_text(path)}</Sequence>\n"
            f"<StartupCondition>{_condition(target.start_at, 'ASAP')}</StartupCondition>\n"
            f"<Constraints>{limit}</Constraints>\n"
            f"<CompletionCondition>{_condition(target.end_at, 'Sequence')}</CompletionCondition>\n"
            "<Steps><Step>Track</Step><Step>Align</Step><Step>Guide</Step></Steps>\n</Job>\n"
        )
    files[str(folder / SCHEDULE_NAME)] = (
        "<?xml version='1.0' encoding='UTF-8'?>\n<SchedulerList version='1.6'>\n"
        f"<Profile>{_text(profile)}</Profile>\n{''.join(jobs)}"
        "<ErrorHandlingStrategy value='0'><delay>0</delay></ErrorHandlingStrategy>\n"
        "<StartupProcedure></StartupProcedure>\n<ShutdownProcedure></ShutdownProcedure>\n"
        "</SchedulerList>\n"
    )
    return files


def keep_jobs(schedule: str, sequences: set[str]) -> str:
    """Take out of a schedule every job but those with the given sequences.

    Parameters
    ----------
    schedule : `str`
        A schedule that `write_plan` made.
    sequences : `set` [`str`]
        The names of the sequence files to keep.

    Returns
    -------
    schedule : `str`
        The schedule with the kept jobs, in their order.
    """

    def kept(match: re.Match[str]) -> str:
        """Give the job back, or nothing.

        Returns
        -------
        job : `str`
            The job's text, or an empty string.
        """
        job = match.group(0)
        return job if any(f"/{name}</Sequence>" in job for name in sequences) else ""

    return _JOB_PATTERN.sub(kept, schedule)


def read_sequence(text: str) -> list[PlanExposure]:
    """Read back the rows of a sequence that `write_plan` made.

    Parameters
    ----------
    text : `str`
        The ``.esq`` document.

    Returns
    -------
    rows : `list` [`PlanExposure`]
        The rows, in order.
    """
    rows = []
    for job in _JOB_PATTERN.findall(text):
        values = dict(re.findall(r"<(Exposure|Filter|Count|Delay)>([^<]*)</", job))
        name = values.get("Filter")
        rows.append(
            PlanExposure(
                filter_name=None if name is None else unescape(name),
                exposure_s=float(values["Exposure"]),
                count=int(values["Count"]),
                delay_s=float(values.get("Delay", 0)),
            )
        )
    return rows


def target_id_of(sequence_path: str) -> str | None:
    """Read the target id from the path of a sequence file.

    Parameters
    ----------
    sequence_path : `str`
        The path, or the ``file://`` address, that Ekos reports for a job.

    Returns
    -------
    target_id : `str` or `None`
        `None` for a sequence that this app did not write.
    """
    match = _SEQUENCE_PATTERN.match(PurePosixPath(sequence_path).name)
    if match is None:
        return None
    try:
        return bytes.fromhex(match.group(1)).decode()
    except ValueError:
        return None


def send_of(sequence_path: str) -> str:
    """Return the id of the send that a sequence file belongs to.

    Parameters
    ----------
    sequence_path : `str`
        The path of the sequence file.

    Returns
    -------
    send_id : `str`
        The name of the folder the file is in.
    """
    return PurePosixPath(sequence_path).parent.name
