"""Purpose: Test what is read of each job of a night.

Description: Ekos' start of each target's job is read from its job list. A
job broken off by one with a set start has a copy that goes on for it, so
the start of its target is then the copy's.

``fixtures/ekos_jobs_with_a_copy.json`` holds three real replies of Ekos
(KStars 3.8.6) to a night in which a job with a set start breaks another one
off, trimmed to the fields read here. A stand-in for Ekos has to give the same
fields.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from wayfindinglib.observation.execution.night_counts import _job_starts
from wayfindinglib.observation.execution.test.test_ekos_session import FakeEkos

NIGHT = datetime(2027, 1, 15, 2, 0, tzinfo=UTC)


def _at(seconds: float) -> datetime:
    """Give a moment of the night.

    Returns
    -------
    moment : `datetime`
        So many seconds after it began.
    """
    return NIGHT + timedelta(seconds=seconds)


def _job(target: str, state: int, start_s: float, end_s: float) -> dict:
    """Make one job as Ekos reports it, with its offset from UTC.

    Returns
    -------
    job : `dict`
        The parts that the times are read from.
    """
    return {
        "name": target,
        "sequence": f"file:///plans/000-t{target.encode().hex()}.esq",
        "state": state,
        "startupTime": _at(start_s).isoformat(),
        "stopTime": _at(end_s).isoformat(),
        # Ekos gives it only for a finish time set by hand.
        "completionTime": "--",
    }


REPLIES = json.loads((Path(__file__).parent / "fixtures" / "ekos_jobs_with_a_copy.json").read_text())
"""``planned``: before anything, ``running``: the first job under way,
``cut_in``: after the job with the set start broke in."""

_TIME_FIELDS = ("startupTime", "stopTime", "completionTime")


def _local(clock: str) -> datetime:
    """Give a moment of the replies' day, in the zone they are in.

    Returns
    -------
    moment : `datetime`
        With its offset.
    """
    return datetime.fromisoformat(f"2026-12-26T{clock}-07:00")


def test_the_real_replies_give_their_starts() -> None:
    """Ekos gives no completion time; a broken-off job gives no time at all."""
    for jobs in REPLIES.values():
        assert {job["completionTime"] for job in jobs} == {"--"}
        assert all(job[field] == "--" for job in jobs if job["state"] == 5 for field in _TIME_FIELDS)

    running = _job_starts(REPLIES["running"])
    assert (running["First"], running["Fixed"]) == (_local("11:39:25"), _local("11:43:06"))
    # Broken off, the first job is passed over and its copy counts.
    assert _job_starts(REPLIES["cut_in"])["First"] == _local("11:44:21")


def test_a_start_without_its_zone_is_not_used() -> None:
    """Which zone it is in cannot be told."""
    job = _job("M 1", 1, 0.0, 600.0)

    assert _job_starts([job | {"startupTime": "2027-01-15T02:00:00"}]) == {}
    assert _job_starts([job | {"startupTime": "--"}]) == {}
    # Ekos gives a set start in UTC before its scheduler runs.
    assert _job_starts([job | {"startupTime": "2027-01-15T02:00:00Z"}]) == {"M 1": _at(0.0)}


def test_a_stand_in_for_ekos_gives_the_real_fields() -> None:
    """Made-up fields let the cards read one that Ekos never fills."""
    made = FakeEkos()._job("<Job><Name>M 1</Name><Sequence>/plans/000-t4d2031.esq</Sequence></Job>")

    assert {field: made[field] for field in _TIME_FIELDS} == dict.fromkeys(_TIME_FIELDS, "--")
    assert set(_TIME_FIELDS) <= set(REPLIES["running"][0])
