"""The one doorway to the stored observations and schedules.

Every write of the plan goes through here, each in one transaction. The writes
that only follow what happened (a send, a count, a skip) are spelled out
here. A change whose rules belong to the planner is given as an edit of the
records to `change`.
"""

from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from wayfindinglib.drivers.butler import DiskButler, PlanRecords

__all__ = [
    "change",
    "give_back_counts",
    "keep_counts",
    "mark_sent",
    "mark_skipped",
    "read",
]


def read(butler: DiskButler) -> PlanRecords:
    """Read the stored observations and schedules.

    Returns
    -------
    records : `PlanRecords`
        The records. Changing them stores nothing.
    """
    return butler.read_plan()


def change[Result](butler: DiskButler, edit: Callable[[PlanRecords], Result]) -> Result:
    """Change the records in one transaction.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    edit : `~collections.abc.Callable`
        Gets the records as stored now and edits them in place. An error it
        raises stores nothing.

    Returns
    -------
    result : `Result`
        What `edit` returned.
    """
    return butler.change_plan(edit)


def keep_counts(
    butler: DiskButler, night: str, send_id: str, counts: Mapping[str, Mapping[int, tuple[int, int]]]
) -> None:
    """Keep what the telescope counts of the pictures of a send.

    A count only grows, and counts only for a row that still asks for as many
    pictures as were sent. Nothing is written when there is nothing new.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    night : `str`
        The night of the send.
    send_id : `str`
        The send.
    counts : `~collections.abc.Mapping`
        By observation id, by a row's place in its plan: the pictures asked
        for when sent, and those taken.
    """

    def grown(item: Any) -> dict[int, int] | None:
        """Give an observation's counts with what is new.

        Returns
        -------
        rows : `dict` [`int`, `int`] or `None`
            `None` when nothing is new, or it is not of this send.
        """
        if item.night != night or (item.telescope_send == send_id and item.telescope_settled):
            return None
        kept = item.telescope_rows or {}
        rows = dict(kept)
        for place, (total, have) in counts.get(item.id, {}).items():
            # A row changed since the send keeps to the library's count.
            if place < len(item.plan.exposures) and item.plan.exposures[place].count == total:
                rows[place] = max(rows.get(place, 0), have)
        return rows if rows != kept or item.telescope_send != send_id else None

    def news(records: PlanRecords) -> list[str]:
        """List the observations with something new.

        Returns
        -------
        ids : `list` [`str`]
            Their ids.
        """
        return [
            key
            for key in counts
            if (item := records.observations.get(key)) is not None and grown(item) is not None
        ]

    def mark(records: PlanRecords) -> None:
        """Store the new counts."""
        for key in news(records):
            item = records.observations[key]
            rows = grown(item)
            item.telescope_rows, item.telescope_send, item.telescope_settled = rows, send_id, False
            item.revision += 1

    if news(butler.read_plan()):
        butler.change_plan(mark)


def give_back_counts(butler: DiskButler, target_ids: Iterable[str]) -> None:
    """Let the library's own count stand again, after a download.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    target_ids : `~collections.abc.Iterable` [`str`]
        The targets whose pictures are in the library now.
    """
    wanted = set(target_ids)

    def mark(records: PlanRecords) -> None:
        """Drop the telescope's counts."""
        for item in records.observations.values():
            if item.target_id in wanted and item.telescope_rows is not None:
                item.telescope_rows, item.telescope_settled = None, True
                item.revision += 1

    butler.change_plan(mark)


def mark_sent(butler: DiskButler, send_id: str, observation_ids: Iterable[str]) -> None:
    """Note that observations were sent to the telescope.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    send_id : `str`
        The send.
    observation_ids : `~collections.abc.Iterable` [`str`]
        What it holds.
    """

    def mark(records: PlanRecords) -> None:
        """Set the send on each."""
        for key in observation_ids:
            item = records.observations.get(key)
            if item is not None:
                item.telescope_send, item.telescope_settled = send_id, False
                item.revision += 1

    butler.change_plan(mark)


def mark_skipped(butler: DiskButler, night: str, target_id: str, holds: set[str]) -> None:
    """End a target for good tonight.

    Parameters
    ----------
    butler : `DiskButler`
        The storage.
    night : `str`
        Tonight.
    target_id : `str`
        The target skipped.
    holds : `set` [`str`]
        The observations that were being taken. All of the target on the
        night's schedule when empty.
    """

    def mark(records: PlanRecords) -> None:
        """Set when each was skipped."""
        schedule = records.schedule_for_night(night)
        for key in [] if schedule is None else schedule.observation_ids:
            item = records.observations.get(key)
            wanted = item is not None and item.target_id == target_id and (not holds or key in holds)
            if wanted and item.skipped_at is None:
                item.skipped_at = datetime.now(UTC)
                item.revision += 1

    butler.change_plan(mark)
