"""Purpose: Read one night's captures, and parts of an Ekos session record.

Description: `get_capture_analysis` judges the pictures of one night. The
other functions here cut an Ekos session record to the sections a reader asked
for, spread over the night, for the status of the session in progress.
Nothing here writes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from astrometricslib.exceptions import NotFoundError
from wayfindinglib.tasks.control_tasks import night_analysis

if TYPE_CHECKING:
    from wayfindinglib.api.observatory.context import ControlContext
    from wayfindinglib.models.session.capture_quality import CaptureSessionAnalysis

EKOS_SECTIONS = (
    "captures",
    "aborted_captures",
    "autofocus_runs",
    "align_events",
    "guide_state_events",
    "mount_state_events",
    "temperatures",
    "mount_positions",
    "equipment",
)
"""The parts of an Ekos session record that can be asked for."""

MAXIMUM_LIMIT = 50
"""Most items of each Ekos section the live status keeps."""


def to_plain(value: Any) -> Any:
    """Turn a result into plain JSON-safe data.

    Parameters
    ----------
    value : `Any`
        A pydantic model, a list or dict of them, or plain data.

    Returns
    -------
    plain : `Any`
        The same content as dicts, lists, strings and numbers. Field names
        are the Python names, not the camelCase aliases.
    """
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {str(key): to_plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [to_plain(item) for item in value]
    return value


def sample_evenly(items: list[Any], count: int) -> list[Any]:
    """Pick items spread evenly across a list, keeping the first and last.

    Parameters
    ----------
    items : `list`
        The items, in time order.
    count : `int`
        How many to keep.

    Returns
    -------
    sample : `list`
        All of ``items`` if there are no more than ``count``, otherwise
        ``count`` of them at even steps.
    """
    if len(items) <= count:
        return items
    if count <= 1:
        return items[:1]
    step = (len(items) - 1) / (count - 1)
    return [items[round(index * step)] for index in range(count)]


def ekos_overview(context: Any) -> dict[str, Any]:
    """Describe an Ekos session in a few fields.

    Parameters
    ----------
    context : `EkosSessionContext`
        The recorded session.

    Returns
    -------
    overview : `dict` [`str`, `Any`]
        Id, night, times, equipment fingerprint, and how many items each
        section holds.
    """
    return {
        "id": context.id,
        "session_id": context.session_id,
        "started_at": context.started_at,
        "ended_at": context.ended_at,
        "equipment_fingerprint": context.equipment.equipment_fingerprint if context.equipment else None,
        "section_counts": {
            name: len(getattr(context, name)) for name in EKOS_SECTIONS if name not in ("equipment",)
        },
    }


def ekos_sections(context: Any, include: list[str], limit: int) -> dict[str, Any]:
    """Pull chosen sections out of an Ekos session record.

    Parameters
    ----------
    context : `EkosSessionContext`
        The recorded session.
    include : `list` [`str`]
        Names from ``EKOS_SECTIONS``.
    limit : `int`
        Most items kept per list section. A longer list is sampled evenly
        so the whole night is still represented.

    Returns
    -------
    sections : `dict` [`str`, `Any`]
        The overview plus each chosen section. A list section reports its
        ``total`` and how many it ``shown``.
    """
    answer: dict[str, Any] = {"overview": ekos_overview(context)}
    for name in include:
        value = getattr(context, name)
        if name == "equipment":
            answer[name] = to_plain(value)
            continue
        shown = sample_evenly(value, limit)
        answer[name] = {"total": len(value), "shown": len(shown), "items": to_plain(shown)}
    return answer


def get_capture_analysis(context: ControlContext, night: str) -> CaptureSessionAnalysis:
    """Analyse one night's captured frames.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the recorded data.
    night : `str`
        The observing night, such as ``"2026-09-24"``.

    Returns
    -------
    analysis : `CaptureSessionAnalysis`
        The night's capture analysis.

    Raises
    ------
    NotFoundError
        If nothing is recorded for the night, or no equipment is active.
    """
    analysis = night_analysis.capture_night_analysis(context, night)
    if analysis is None:
        raise NotFoundError(
            f"Nothing is recorded for the capture analysis of night {night!r}.", details={"night": night}
        )
    return analysis
