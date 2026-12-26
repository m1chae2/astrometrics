"""Purpose: Gather the live Ekos files and report the session's status.

Description: Downloads the telescope computer's latest Ekos analyze log and
KStars text log, reads them, and hands the records to
`wayfindinglib.observatory.performance.nights.live_status`. This module only
moves
files
and picks the newest of each; the judging is done in the pure functions
there.
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Any

from astrometricslib.exceptions import InvalidArgumentError
from wayfindinglib.drivers.ekos.analyze_log_parser import parse_ekos_analyze_log
from wayfindinglib.drivers.ekos.kstars_log_parser import parse_dither_events
from wayfindinglib.models.session.live_session_status import LiveSessionStatus
from wayfindinglib.observatory.performance.nights.live_status import summarize_live_session
from wayfindinglib.observatory.performance.nights.night_history import (
    EKOS_SECTIONS,
    MAXIMUM_LIMIT,
    ekos_sections,
)

if TYPE_CHECKING:
    from wayfindinglib.observatory.control.context import ControlContext

logger = logging.getLogger(__name__)


def _newest_analyze_log(directory: str) -> str | None:
    """Return the newest Ekos analyze log in `directory`.

    Parameters
    ----------
    directory : `str`
        Folder holding the downloaded logs.

    Returns
    -------
    path : `str` or `None`
        The file whose name carries the latest timestamp, or `None` if
        there is none.
    """
    if not os.path.isdir(directory):
        return None
    names = sorted(n for n in os.listdir(directory) if n.startswith("ekos-") and n.endswith(".analyze"))
    return os.path.join(directory, names[-1]) if names else None


def _newest_kstars_log(directory: str) -> str | None:
    """Return the most recently written KStars text log.

    Parameters
    ----------
    directory : `str`
        Folder holding the downloaded logs; the KStars logs are in its
        ``kstars_logs`` subfolder.

    Returns
    -------
    path : `str` or `None`
        The newest file by modification time, or `None` if there is none.
    """
    folder = os.path.join(directory, "kstars_logs")
    if not os.path.isdir(folder):
        return None
    paths = [
        os.path.join(folder, n) for n in os.listdir(folder) if n.startswith("log_") and n.endswith(".txt")
    ]
    return max(paths, key=os.path.getmtime) if paths else None


def get_live_session_status(
    context: ControlContext,
    destination_dir: str,
    window_minutes: float | None = None,
    refresh: bool = True,
    include: list[str] | None = None,
    limit: int = 10,
) -> LiveSessionStatus | dict[str, str] | None:
    """Read the live Ekos files and judge the current session.

    Parameters
    ----------
    context : `ControlContext`
        Supplies `remote_transfer_driver`.
    destination_dir : `str`
        Local folder the logs are downloaded into and read from.
    window_minutes : `float`, optional
        Length of the recent-guiding window, in minutes. `None` uses the
        live status's own window (ten minutes).
    refresh : `bool`, optional
        Whether to download the latest logs first. `False` reads what is
        already in `destination_dir`.
    include : `list` [`str`], optional
        Sections of the Ekos record to attach under ``details`` (see
        `night_history.EKOS_SECTIONS`), such as ``autofocus_runs``.
    limit : `int`, optional
        Most items kept per section; a longer list is sampled evenly.

    Returns
    -------
    status : `LiveSessionStatus` or `None`
        The session's status; `None` if no readable analyze log exists.

    Raises
    ------
    InvalidArgumentError
        If `include` names an unknown section.
    """
    unknown = [name for name in (include or []) if name not in EKOS_SECTIONS]
    if unknown:
        raise InvalidArgumentError(f"Unknown section(s) {unknown}. Choose from: {', '.join(EKOS_SECTIONS)}.")
    if refresh:
        driver = context.remote_transfer_driver
        for method_name in ("download_ekos_analyze_logs", "download_kstars_logs"):
            download = getattr(driver, method_name, None)
            if download is None:
                logger.info("Remote-transfer driver has no %s; using local files only", method_name)
                continue
            download(destination_dir)

    analyze_path = _newest_analyze_log(destination_dir)
    if analyze_path is None:
        return None
    parsed = parse_ekos_analyze_log(analyze_path)
    if parsed is None:
        return None
    context, guide_stats = parsed

    kstars_path = _newest_kstars_log(destination_dir)
    dithers = parse_dither_events(kstars_path) if kstars_path else []
    status = summarize_live_session(
        context,
        guide_stats,
        dithers,
        analyze_file=os.path.basename(analyze_path),
        kstars_log_file=os.path.basename(kstars_path) if kstars_path else None,
        window_s=None if window_minutes is None else window_minutes * 60.0,
    )
    if include:
        sections = ekos_sections(context, include, max(1, min(int(limit), MAXIMUM_LIMIT)))
        sections.pop("overview", None)
        status.details = sections
    return status


MAXIMUM_STATUS_CHARACTERS = 30_000
"""Largest live status, measured as indented JSON. A caller that relays the
status as text may cut it at 40,000 characters, in the middle of the data.
A client's adapter may cut it further."""


def _status_size(status: LiveSessionStatus) -> int:
    """Measure a status as the number of characters of its JSON.

    Parameters
    ----------
    status : `LiveSessionStatus`
        The status.

    Returns
    -------
    size : `int`
        Its length in characters as indented JSON.
    """
    return len(status.model_dump_json(indent=2))


def fit_status_to_budget(
    status: LiveSessionStatus, budget: int = MAXIMUM_STATUS_CHARACTERS
) -> LiveSessionStatus:
    """Make a status fit under a size limit by dropping its oldest items.

    The lists of exposures, excursions and dithers, and every list in a
    ``details`` section, run oldest first. While the status is too long,
    the longest of them is cut to its newest half. Each cut adds a line to
    ``unavailable`` so the reader knows the list is partial.

    Parameters
    ----------
    status : `LiveSessionStatus`
        The status. It is changed in place.
    budget : `int`, optional
        Largest allowed size in characters of indented JSON.

    Returns
    -------
    status : `LiveSessionStatus`
        The same status, now within the budget, or with every list cut to
        one item if even that is too long.
    """
    while _status_size(status) > budget:
        candidates: list[tuple[int, str, list[Any]]] = [
            (len(getattr(status, name)), name, getattr(status, name))
            for name in ("exposures", "excursions", "dithers")
        ]
        for section, value in status.details.items():
            if isinstance(value, dict) and isinstance(value.get("items"), list):
                candidates.append((len(value["items"]), f"details.{section}", value["items"]))
        length, name, items = max(candidates, key=lambda candidate: candidate[0], default=(0, "", []))
        if length <= 1:
            break
        kept = items[length // 2 :]
        items[:] = kept
        for value in status.details.values():
            if isinstance(value, dict) and value.get("items") is items:
                value["shown"] = len(kept)
        status.unavailable.append(f"{name}: only the newest {len(kept)} of {length} items are shown.")
    return status


LIVE_SECTION_ITEMS = 10
"""Most items of each included Ekos section the live status keeps; a longer
list is sampled evenly, keeping the first and the last."""


def get_live_status(
    context: ControlContext,
    window_min: float | None = None,
    force: bool = False,
    include: list[str] | None = None,
) -> LiveSessionStatus:
    """Report how the current observing session is going, right now.

    It gives the ``run`` part of `observatory.get_status`.

    Parameters
    ----------
    context : `ControlContext`
        Supplies the remote-transfer driver and the log folder.
    window_min : `float`, optional
        Length of the recent-guiding window, in minutes. `None` uses the
        live status's own window (ten minutes).
    force : `bool`, optional
        Copy the newest Ekos and KStars logs from the observatory computer
        first. `False` reads the logs already copied (by
        ``observatory.remote.download_logs`` or an earlier call).
    include : `list` [`str`], optional
        Sections of tonight's Ekos record to add under ``details`` (names
        from `night_history.EKOS_SECTIONS`), each sampled to
        `LIVE_SECTION_ITEMS` items.

    Returns
    -------
    status : `LiveSessionStatus`
        Kept under `MAXIMUM_STATUS_CHARACTERS` of JSON.

    Raises
    ------
    NotFoundError
        If no readable Ekos analyze log exists.

    Notes
    -----
    Raises `InvalidArgumentError` if `include` names an unknown section.
    """
    from astrometricslib.exceptions import NotFoundError

    directory = context.ekos_log_directory()
    status = get_live_session_status(
        context,
        directory,
        window_minutes=window_min,
        refresh=force,
        include=include,
        limit=LIVE_SECTION_ITEMS,
    )
    if status is None:
        raise NotFoundError(
            f"No readable Ekos analyze log found in {directory}.", details={"destination_dir": directory}
        )
    return fit_status_to_budget(status)
