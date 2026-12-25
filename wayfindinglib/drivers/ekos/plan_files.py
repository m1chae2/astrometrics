"""Purpose: Write the two files that hand a night to Ekos.

Description: Ekos, the part of KStars that runs a telescope, reads a
*schedule* (``.esl``) that lists targets, and for each target a *sequence*
(``.esq``) that lists exposures. `write_plan` makes their text. It writes no
file and sends nothing.

The library's target id travels in the name of the sequence file, written as
hexadecimal digits, so that any id maps back exactly. The job name is the
target's name, because Ekos names the picture folders after it.

Ekos also focuses by itself. Every sequence says, in full, when to focus
again: after the focuser temperature has changed by a set amount, and at no
other time. Full means that settings left in Ekos from earlier do not stay.
One job of a send also focuses after its slew, which gives Ekos the
temperature to measure the change from.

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
    "SENT_NAME",
    "PlanExposure",
    "PlanTarget",
    "camera_settings",
    "keep_jobs",
    "read_sequence",
    "send_of",
    "target_id_of",
    "write_plan",
]

SENT_NAME = "sent.json"
"""The file in a send's folder that says which observations each job holds."""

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
    gain: int | None = None
    offset: int | None = None
    dither_every: int = -1
    """Dither after this many frames; -1 never."""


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
    observations: tuple[tuple[str, tuple[tuple[int, int, int], ...]], ...] = ()
    """The observations the job holds: each id with its rows of sky pictures,
    as their place in the plan, the pictures they ask for in all, and those the
    job takes."""
    dither_pixels: float | None = None
    """The size of the dither in main camera pixels, if the target dithers."""
    refocus_degc: float | None = None
    """Focus again after the focuser temperature changed this much, in
    degrees Celsius. `None` never focuses again."""


_STEPS = "<Steps><Step>Track</Step><Step>Align</Step><Step>Guide</Step></Steps>"
"""What a job does before its pictures."""

_FOCUS_STEPS = "<Steps><Step>Track</Step><Step>Focus</Step><Step>Align</Step><Step>Guide</Step></Steps>"
"""The same with an autofocus after the slew."""

_STARTS_AT_ONCE = "<StartupCondition><Condition>ASAP</Condition></StartupCondition>"
"""Marks a job that waits for no time."""


def _refocus_rules(degc: float | None) -> str:
    """Write when Ekos focuses again during a sequence.

    Returns
    -------
    elements : `str`
        The four rules, each on its own line.
    """
    delta = (
        "<RefocusOnTemperatureDelta enabled='false'>1</RefocusOnTemperatureDelta>"
        if degc is None
        else f"<RefocusOnTemperatureDelta enabled='true'>{degc:g}</RefocusOnTemperatureDelta>"
    )
    return (
        f"<HFRCheck enabled='false'></HFRCheck>\n{delta}\n"
        "<RefocusEveryN enabled='false'>60</RefocusEveryN>\n<RefocusOnMeridianFlip enabled='false'/>\n"
    )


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


def camera_settings(gain: int | None, offset: int | None) -> str:
    """Write the gain and offset of a row, as Ekos keeps them.

    A camera has them as two numbers or as parts of one set of controls.
    Both are written; Ekos 3.8.6 skips what the camera does not have.

    Parameters
    ----------
    gain, offset : `int` or `None`
        The row's settings. `None` leaves the camera as it is.

    Returns
    -------
    element : `str`
        The ``Properties`` element, or nothing.
    """

    def vector(name: str, elements: str) -> str:
        """Write one property of the camera.

        Returns
        -------
        element : `str`
            The ``PropertyVector``.
        """
        return f"<PropertyVector name='{name}'>{elements}</PropertyVector>"

    def one(name: str, value: int) -> str:
        """Write one number of a property.

        Returns
        -------
        element : `str`
            The ``OneElement``.
        """
        return f"<OneElement name='{name}'>{value:d}</OneElement>"

    vectors, controls = "", ""
    for value, vector_name, element, control in (
        (gain, "CCD_GAIN", "GAIN", "Gain"),
        (offset, "CCD_OFFSET", "OFFSET", "Offset"),
    ):
        if value is not None:
            vectors += vector(vector_name, one(element, value))
            controls += one(control, value)
    if not controls:
        return ""
    return f"<Properties>{vectors}{vector('CCD_CONTROLS', controls)}</Properties>"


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
        + camera_settings(row.gain, row.offset)
        + f"<GuideDitherPerJob>{row.dither_every}</GuideDitherPerJob>\n"
        + f"<PlaceholderFormat>/%t/%T/%F/{send_id}/%t_%T_%F_%e_%D</PlaceholderFormat>"
        f"<PlaceholderSuffix>3</PlaceholderSuffix>\n"
        f"<FITSDirectory>{_text(pictures_path)}</FITSDirectory><UploadMode>0</UploadMode></Job>\n"
        for row in target.exposures
    )
    return (
        "<?xml version='1.0' encoding='UTF-8'?>\n<SequenceQueue version='2.6'>\n"
        f"{_refocus_rules(target.refocus_degc)}{jobs}</SequenceQueue>\n"
    )


def write_plan(
    targets: Sequence[PlanTarget],
    *,
    plans_path: str,
    send_id: str,
    profile: str,
    pictures_path: str,
    frame_size_px: tuple[int, int],
    after_night: str | None = None,
    shutdown_enabled: bool = True,
) -> dict[str, str]:
    """Write the schedule and the sequences of one send.

    Every target is tracked, aligned by plate solving and guided. A target
    that fails is given up after Ekos's own five tries and is not started
    again (error handling strategy 0), so the night goes on with the next.
    The job that starts first also focuses.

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
    after_night : `str`, optional
        A queue of closing tasks to run in place of the usual one
        (`dark_files`). Without it the schedule leaves that as it is set.
    shutdown_enabled : `bool`, optional
        Whether the named queue runs; with `after_night` only.

    Returns
    -------
    files : `dict` [`str`, `str`]
        The text of each file by its path. The schedule is the last.
    """
    folder = PurePosixPath(plans_path) / send_id
    files: dict[str, str] = {}
    jobs = []
    first = min(
        range(len(targets)),
        key=lambda place: (targets[place].start_at is not None, targets[place].start_at or 0),
        default=0,
    )
    seen: dict[str, int] = {}
    for order, target in enumerate(targets):
        # Jobs that save into one folder count each other's pictures in Ekos,
        # so a later job of the same target gets a folder of its own.
        seen[target.target_id] = seen.get(target.target_id, 0) + 1
        number = seen[target.target_id]
        saved_as = send_id if number == 1 else f"{send_id}-{number}"
        path = str(folder / f"{order:03d}-t{target.target_id.encode().hex()}.esq")
        files[path] = _sequence(target, saved_as, pictures_path, frame_size_px)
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
            f"{_FOCUS_STEPS if order == first else _STEPS}\n</Job>\n"
        )
    files[str(folder / SCHEDULE_NAME)] = (
        "<?xml version='1.0' encoding='UTF-8'?>\n<SchedulerList version='1.6'>\n"
        f"<Profile>{_text(profile)}</Profile>\n{''.join(jobs)}"
        "<ErrorHandlingStrategy value='0'><delay>0</delay></ErrorHandlingStrategy>\n"
        f"<StartupProcedure></StartupProcedure>\n{_shutdown(after_night, shutdown_enabled)}\n"
        "</SchedulerList>\n"
    )
    return files


def _shutdown(after_night: str | None, enabled: bool) -> str:
    """Write the shutdown procedure of a schedule.

    Returns
    -------
    element : `str`
        Empty, or naming the queue to run.
    """
    if after_night is None:
        return "<ShutdownProcedure></ShutdownProcedure>"
    return (
        f"<ShutdownProcedure enabled='{str(enabled).lower()}'>"
        f"<PreShutdownQueue>{_text(after_night)}</PreShutdownQueue></ShutdownProcedure>"
    )


def keep_jobs(schedule: str, sequences: set[str], *, focus: bool = False) -> str:
    """Take out of a schedule every job but those with the given sequences.

    Parameters
    ----------
    schedule : `str`
        A schedule that `write_plan` made.
    sequences : `set` [`str`]
        The names of the sequence files to keep.
    focus : `bool`, optional
        Whether a kept job is to focus after its slew: the first that waits
        for no time, or else the first. No other job does.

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
        if not any(f"/{name}</Sequence>" in job for name in sequences):
            return ""
        return job.replace(_FOCUS_STEPS, _STEPS)

    result = _JOB_PATTERN.sub(kept, schedule)
    jobs = _JOB_PATTERN.findall(result)
    if focus and jobs:
        chosen = next((job for job in jobs if _STARTS_AT_ONCE in job), jobs[0])
        result = result.replace(chosen, chosen.replace(_STEPS, _FOCUS_STEPS), 1)
    return result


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
