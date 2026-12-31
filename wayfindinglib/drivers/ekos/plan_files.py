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
import shlex
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import PurePosixPath
from xml.sax.saxutils import escape, quoteattr, unescape

from wayfindinglib.models.session.night_session import EKOS_TIMED_FIRST_S

__all__ = [
    "SCHEDULE_NAME",
    "SENT_NAME",
    "PlanExposure",
    "PlanTarget",
    "camera_settings",
    "job_count",
    "keep_jobs",
    "names_of",
    "read_sequence",
    "send_of",
    "sequences_of",
    "target_id_of",
    "with_jobs",
    "without_copies",
    "write_capture",
    "write_plan",
    "write_shutdown",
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
    not_before: datetime | None = None
    """The earliest moment of the first picture, held by a script on the
    telescope computer (`_wait_script`). `None` holds nothing."""
    observations: tuple[tuple[str, tuple[tuple[int, int, int], ...]], ...] = ()
    """The observations the job holds: each id with its rows of sky pictures,
    as their place in the plan, the pictures they ask for in all, and those the
    job takes."""
    dither_pixels: float | None = None
    """The size of the dither in main camera pixels, if the target dithers."""
    unaided: bool = False
    """Whether the job only tracks, with no focus, plate solve or guiding
    (`unaided`)."""
    refocus_degc: float | None = None
    """Focus again after the focuser temperature changed this much, in
    degrees Celsius. `None` never focuses again."""


_UNAIDED_STEPS = "<Steps><Step>Track</Step></Steps>"
"""What a job does by day: focusing, plate solving and guiding need stars."""

_STEPS = "<Steps><Step>Track</Step><Step>Align</Step><Step>Guide</Step></Steps>"
"""What a job does before its pictures."""

_FOCUS_STEPS = "<Steps><Step>Track</Step><Step>Focus</Step><Step>Align</Step><Step>Guide</Step></Steps>"
"""The same with an autofocus after the slew."""

_START_TIME = re.compile(r'<StartupCondition><Condition value="([^"]+)">At</Condition></StartupCondition>')
"""Finds the time a job is to start at."""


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


def unaided(target: PlanTarget) -> PlanTarget:
    """Give a target as it is taken with no stars to work with.

    Parameters
    ----------
    target : `PlanTarget`
        The target.

    Returns
    -------
    target : `PlanTarget`
        The same, only tracked: no dither and no refocus either.
    """
    rows = [replace(row, dither_every=-1) for row in target.exposures]
    return replace(target, unaided=True, exposures=rows, dither_pixels=None, refocus_degc=None)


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
    """Write a time in UTC.

    Returns
    -------
    text : `str`
        ISO 8601 in UTC, to the second.
    """
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _scheduled(value: datetime, utc_offset: timedelta | None) -> str:
    """Write the time of a schedule's condition the way Ekos reads it.

    Ekos takes a time given in UTC (with a ``Z``) for one that is off by the
    offset of its site: it works out the right clock time and then calls it
    UTC again (KStars 3.8.3 and 3.8.6, ``schedulerjob.cpp``,
    ``getNextPossibleStartTime``). East of Greenwich a job two minutes away
    then looks hours away, and west of it the job looks due at once. A time
    given in the offset of KStars's own clock is read as meant.

    Returns
    -------
    text : `str`
        ISO 8601 with the offset, or in UTC when the offset is not known.
    """
    if utc_offset is None:
        return _moment(value)
    return value.astimezone(timezone(utc_offset)).isoformat(timespec="seconds")


def _condition(at: datetime | None, otherwise: str, utc_offset: timedelta | None) -> str:
    """Write one start or completion condition.

    Returns
    -------
    element : `str`
        The ``Condition`` element.
    """
    if at is None:
        return f"<Condition>{otherwise}</Condition>"
    return f"<Condition value={quoteattr(_scheduled(at, utc_offset))}>At</Condition>"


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


def _steps_of(target: PlanTarget, is_first: bool) -> str:
    """Write what a job does before its pictures.

    Returns
    -------
    element : `str`
        The steps; the job that runs first also focuses.
    """
    if target.unaided:
        return _UNAIDED_STEPS
    return _FOCUS_STEPS if is_first else _STEPS


def _sequence(
    target: PlanTarget,
    send_id: str,
    pictures_path: str,
    frame_size_px: tuple[int, int],
    wait_script: str | None = None,
    end_script: str | None = None,
) -> str:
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
        f"<FITSDirectory>{_text(pictures_path)}</FITSDirectory><UploadMode>0</UploadMode>"
        + (f"<PreJobScript>{_text(wait_script)}</PreJobScript>" if wait_script and place == 0 else "")
        + (
            f"<PostJobScript>{_text(end_script)}</PostJobScript>"
            if end_script and place == len(target.exposures) - 1
            else ""
        )
        + "</Job>\n"
        for place, row in enumerate(target.exposures)
    )
    return (
        "<?xml version='1.0' encoding='UTF-8'?>\n<SequenceQueue version='2.6'>\n"
        f"{_refocus_rules(target.refocus_degc)}{jobs}</SequenceQueue>\n"
    )


def write_capture(
    row: PlanExposure, *, send_id: str, pictures_path: str, frame_size_px: tuple[int, int]
) -> str:
    """Write the sequence of a capture outside a night: one row.

    Parameters
    ----------
    row : `PlanExposure`
        The pictures.
    send_id : `str`
        The name of the folder they are saved in, as for a night.
    pictures_path : `str`
        The folder on the telescope computer that pictures are saved under.
    frame_size_px : `tuple` [`int`, `int`]
        The width and height of the camera's sensor.

    Returns
    -------
    sequence : `str`
        The ``.esq`` document. Ekos puts the target's name in the file names.
    """
    target = PlanTarget(target_id="", name="", ra_hours=0.0, dec_deg=0.0, exposures=[row])
    return _sequence(target, send_id, pictures_path, frame_size_px)


RELEASE_NAME = "wait-over"
"""Written into the send's folder to end a waiting script (`_wait_script`)."""

WAITING_SUFFIX = "-waiting"
"""Ends the name of the file a script keeps while it waits."""

_LONGEST_WAIT_S = 1800
"""A script gives up after this long. Ekos starts a job at most about 25
minutes before the time of its first picture."""


def _wait_script(until: datetime, folder: str, order: int) -> str:
    """Write the script that holds a target's first picture until its time.

    Ekos may start a job with a time well before it, so the time of the first
    picture is held by the job's pre-job script. It waits on the telescope
    computer's clock, the one Ekos uses, never fails, and ends when the app
    writes a new `RELEASE_NAME` file.

    Returns
    -------
    text : `str`
        A shell script.
    """
    over = shlex.quote(f"{folder}/{RELEASE_NAME}")
    waiting = shlex.quote(f"{folder}/{order:03d}{WAITING_SUFFIX}")
    return f"""#!/bin/sh
# Holds the first picture until {_moment(until)}.
was=$(cat {over} 2>/dev/null)
n=0
while [ "$(date +%s)" -lt {int(until.timestamp())} ] && [ "$n" -lt {_LONGEST_WAIT_S} ]; do
    [ "$(cat {over} 2>/dev/null)" = "$was" ] || break
    echo {int(until.timestamp())} > {waiting}
    sleep 1
    n=$((n + 1))
done
rm -f {waiting}
exit 0
"""


def _first_to_run(starts: Sequence[datetime | None], now: datetime) -> int:
    """Say which job Ekos runs first.

    Parameters
    ----------
    starts : `~collections.abc.Sequence` [`~datetime.datetime` or `None`]
        The time each job is to start at, in order.
    now : `~datetime.datetime`
        When the schedule starts.

    Returns
    -------
    place : `int`
        The job with a time that is near or past, else the first without a
        time, else the one with the earliest time. 0 with no jobs.
    """

    def order(place: int) -> tuple[int, float, int]:
        """Rank one job.

        Returns
        -------
        rank : `tuple` [`int`, `float`, `int`]
            The smallest runs first.
        """
        start = starts[place]
        if start is None:
            return (1, 0.0, place)
        left_s = (start - now).total_seconds()
        return (0 if left_s <= EKOS_TIMED_FIRST_S else 2, left_s, place)

    return min(range(len(starts)), key=order, default=0)


def _with_copies(jobs: Sequence[str], targets: Sequence[PlanTarget]) -> list[str]:
    """Add the copies of the jobs that a job with a set start can interrupt.

    A copy keeps the ordinary start. One with a set start of its own would
    itself break off the job it is to wait for. It comes after both the job it
    copies, so that it cannot run while that one can, and the job with the set
    start, so that Ekos takes it up next.

    Parameters
    ----------
    jobs : `~collections.abc.Sequence` [`str`]
        The jobs, one for each target, in order.
    targets : `~collections.abc.Sequence` [`PlanTarget`]
        Their targets.

    Returns
    -------
    jobs : `list` [`str`]
        The jobs with the copies among them.
    """
    after: dict[int, list[str]] = {}
    for timed, fixed in enumerate(targets):
        if fixed.start_at is None:
            continue
        for place, target in enumerate(targets):
            if target.start_at is None:
                copy = jobs[place].replace(_FOCUS_STEPS, _STEPS)
                after.setdefault(max(timed, place), []).append(copy)
    return [item for place, job in enumerate(jobs) for item in (job, *after.get(place, []))]


def job_count(schedule: str) -> int:
    """Count the jobs of a schedule, copies included.

    Parameters
    ----------
    schedule : `str`
        A schedule that `write_plan` made.

    Returns
    -------
    count : `int`
        The jobs Ekos is to list.
    """
    return len(_JOB_PATTERN.findall(schedule))


def without_copies(schedule: str) -> str:
    """Take the copies out of a schedule.

    Without "Remember job progress" a copy would take its target's pictures
    all over again.

    Parameters
    ----------
    schedule : `str`
        A schedule that `write_plan` made.

    Returns
    -------
    schedule : `str`
        The schedule with one job for each sequence.
    """
    seen: set[str] = set()

    def first(match: re.Match[str]) -> str:
        """Keep a job when its sequence has not come yet.

        Returns
        -------
        job : `str`
            The job, or nothing.
        """
        sequence = re.search(r"<Sequence>.*?</Sequence>", match[0])
        key = match[0] if sequence is None else sequence[0]
        if key in seen:
            return ""
        seen.add(key)
        return match[0]

    return _JOB_PATTERN.sub(first, schedule)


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
    now: datetime | None = None,
    end_script: str | None = None,
    first_order: int = 0,
    utc_offset: timedelta | None = None,
) -> dict[str, str]:
    """Write the schedule and the sequences of one send.

    Every target is tracked, aligned by plate solving and guided. A target
    that fails is given up after Ekos's own five tries and is not started
    again (error handling strategy 0), so the night goes on with the next.
    The job that Ekos runs first also focuses.

    A job with a set start takes the telescope from one that is running, and
    Ekos does not go back to that one. So each job that may be running then
    also has a copy, listed after the job with the set start: the same
    sequence, so that with Ekos's "Remember job progress" it takes only the
    pictures still missing, and is passed over when none are.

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
    now : `~datetime.datetime`, optional
        When the schedule starts; the present moment if not given.
    end_script : `str`, optional
        A script that Ekos runs when a job's last pictures are taken, and
        waits for.
    utc_offset : `~datetime.timedelta`, optional
        How far KStars's own clock is ahead of UTC, for the times of the
        conditions (`_scheduled`). `None` writes them in UTC.
    first_order : `int`, optional
        The first number of the job files. Above zero the list replaces one of
        the same send, and each job saves its pictures in its own folder.

    Returns
    -------
    files : `dict` [`str`, `str`]
        The text of each file by its path. The schedule is the last.
    """
    folder = PurePosixPath(plans_path) / send_id
    files: dict[str, str] = {}
    jobs = []
    first = _first_to_run([target.start_at for target in targets], now or datetime.now(UTC))
    seen: dict[str, int] = {}
    for order, target in enumerate(targets, first_order):
        # Jobs that save into one folder count each other's pictures in Ekos,
        # so a later job of the same target gets a folder of its own.
        seen[target.target_id] = seen.get(target.target_id, 0) + 1
        number = seen[target.target_id]
        saved_as = send_id if number == 1 else f"{send_id}-{number}"
        if first_order:
            # Ekos counts pictures already in a job's folder as taken, so a
            # job of a changed night gets a folder of its own.
            saved_as = f"{send_id}-n{order}"
        path = str(folder / f"{order:03d}-t{target.target_id.encode().hex()}.esq")
        script = None
        if target.not_before is not None:
            script = str(folder / f"{order:03d}-wait.sh")
            files[script] = _wait_script(target.not_before, str(folder), order)
        files[path] = _sequence(target, saved_as, pictures_path, frame_size_px, script, end_script)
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
            f"<StartupCondition>{_condition(target.start_at, 'ASAP', utc_offset)}</StartupCondition>\n"
            f"<Constraints>{limit}</Constraints>\n"
            f"<CompletionCondition>{_condition(target.end_at, 'Sequence', utc_offset)}"
            "</CompletionCondition>\n"
            f"{_steps_of(target, order == first_order + first)}\n</Job>\n"
        )
    files[str(folder / SCHEDULE_NAME)] = (
        "<?xml version='1.0' encoding='UTF-8'?>\n<SchedulerList version='1.6'>\n"
        f"<Profile>{_text(profile)}</Profile>\n{''.join(_with_copies(jobs, targets))}"
        "<ErrorHandlingStrategy value='0'><delay>0</delay></ErrorHandlingStrategy>\n"
        f"<StartupProcedure></StartupProcedure>\n{_shutdown(after_night, shutdown_enabled)}\n"
        "</SchedulerList>\n"
    )
    return files


def names_of(schedule: str) -> list[tuple[str, str]]:
    """List the jobs of a schedule.

    Parameters
    ----------
    schedule : `str`
        A schedule that `write_plan` made.

    Returns
    -------
    jobs : `list` [`tuple`]
        The name and the sequence file name of each, in order.
    """
    return [
        (unescape(name), PurePosixPath(unescape(sequence)).name)
        for job in _JOB_PATTERN.findall(schedule)
        for name, sequence in zip(
            re.findall(r"<Name>(.*?)</Name>", job),
            re.findall(r"<Sequence>(.*?)</Sequence>", job),
            strict=True,
        )
    ]


def sequences_of(schedule: str) -> list[str]:
    """List the sequence files that a schedule's jobs name.

    Parameters
    ----------
    schedule : `str`
        A schedule that `write_plan` made.

    Returns
    -------
    names : `list` [`str`]
        Their names, in the order of the jobs, each once.
    """
    names = [
        PurePosixPath(unescape(match)).name
        for job in _JOB_PATTERN.findall(schedule)
        for match in re.findall(r"<Sequence>(.*?)</Sequence>", job)
    ]
    return list(dict.fromkeys(names))


def with_jobs(schedule: str, old: str, keep: set[str]) -> str:
    """Put jobs of an older schedule before those of a new one.

    Parameters
    ----------
    schedule : `str`
        The new schedule, whose settings are kept.
    old : `str`
        The schedule that Ekos has.
    keep : `set` [`str`]
        The names of the sequence files whose jobs stay as they are, copies
        included.

    Returns
    -------
    schedule : `str`
        The new schedule with the kept jobs first.
    """
    kept = "".join(
        job for job in _JOB_PATTERN.findall(old) if any(f"/{name}</Sequence>" in job for name in keep)
    )
    first = _JOB_PATTERN.search(schedule)
    place = first.start() if first else schedule.index("<ErrorHandlingStrategy")
    return schedule[:place] + kept + schedule[place:]


def write_shutdown(queue: str, enabled: bool) -> str:
    """Write a schedule with no jobs that only sets the shutdown procedure.

    Parameters
    ----------
    queue : `str`
        The queue of closing tasks. Empty for none.
    enabled : `bool`
        Whether Ekos runs it.

    Returns
    -------
    schedule : `str`
        The ``.esl`` document.
    """
    return (
        "<?xml version='1.0' encoding='UTF-8'?>\n<SchedulerList version='1.6'>\n"
        f"{_shutdown(queue, enabled)}\n</SchedulerList>\n"
    )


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


def keep_jobs(schedule: str, sequences: set[str], *, focus: bool = False, now: datetime | None = None) -> str:
    """Take out of a schedule every job but those with the given sequences.

    Parameters
    ----------
    schedule : `str`
        A schedule that `write_plan` made.
    sequences : `set` [`str`]
        The names of the sequence files to keep.
    focus : `bool`, optional
        Whether the kept job that Ekos runs first is to focus after its
        slew. No other job does.
    now : `~datetime.datetime`, optional
        When the schedule starts; the present moment if not given.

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
        times = [_START_TIME.search(job) for job in jobs]
        starts = [None if found is None else datetime.fromisoformat(found[1]) for found in times]
        chosen = jobs[_first_to_run(starts, now or datetime.now(UTC))]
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
