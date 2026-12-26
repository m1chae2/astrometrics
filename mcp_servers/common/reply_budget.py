"""Purpose: Keep the replies of the MCP tools short enough to send.

Description: The MCP tools cut a reply longer than 40,000 characters, and a
cut reply is no longer valid JSON. Many replies grow with the library: a
target's frames, a star's light curve and spectrum and a night's guiding
samples. The library itself returns them in full, to every caller. The MCP
layer calls `shape_reply` on a tool's reply before it sends it. This module,
which belongs to the MCP servers and not to the library, holds what that
needs, in one place:

* the limit, and the budget a reply must meet (the limit less 10 percent
  headroom);
* a measure of a reply made the way the MCP tool registry makes its own
  (``model_dump()`` and compact ``json.dumps`` with ``default=str``), so a
  reply that fits here is not cut there;
* `HEAVY_LISTS`, the one table of heavy lists (a model's field, a list or a
  table, and how many items or rows it keeps), and ``shape_reply``, the
  entry point the tool registry calls: it cuts the heavy lists until the reply
  fits, and gives back a note for each list it cut that says what was left out
  and how to ask for it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from astropy.table import Table
from pydantic import BaseModel

MAXIMUM_REPLY_CHARACTERS = 40_000
"""The reply limit of the MCP tools (`MAXIMUM_REPLY_BYTES` in the MCP tool
registry). A test compares the two."""

REPLY_HEADROOM_FRACTION = 0.10
"""Share of the limit kept free, because the registry may add a note and the
two measures can differ by a few characters. Design estimate."""


def reply_budget(limit: int = MAXIMUM_REPLY_CHARACTERS) -> int:
    """Give the number of characters a reply may have.

    Parameters
    ----------
    limit : `int`, optional
        The reply limit.

    Returns
    -------
    budget : `int`
        The limit less the headroom.
    """
    return int(limit * (1.0 - REPLY_HEADROOM_FRACTION))


def serialize_reply(value: Any) -> Any:
    """Turn models and records into plain JSON-ready values, recursively.

    The MCP tool registry sends what this gives.

    Parameters
    ----------
    value : `Any`
        Value to convert.

    Returns
    -------
    serialized : `Any`
        The value as plain dicts, lists and scalars: a value with a
        ``serialize`` method gives its result, then ``model_dump()`` (field
        names, Python values), then ``to_dict()``.
    """
    if callable(getattr(value, "serialize", None)):
        return value.serialize()
    if callable(getattr(value, "model_dump", None)):
        return value.model_dump()
    if callable(getattr(value, "to_dict", None)):
        return value.to_dict()
    if isinstance(value, list | tuple):
        return [serialize_reply(item) for item in value]
    if isinstance(value, dict):
        return {key: serialize_reply(item) for key, item in value.items()}
    return value


def reply_characters(model: Any) -> int:
    """Count the characters of a reply's compact JSON.

    The text is made the way the MCP tool registry makes it:
    `serialize_reply` (for a model, ``model_dump()``: field names, Python
    values) and compact ``json.dumps`` with ``default=str``.

    Parameters
    ----------
    model : `Any`
        The reply.

    Returns
    -------
    characters : `int`
        The length of the text an MCP tool would send.
    """
    return len(json.dumps(serialize_reply(model), separators=(",", ":"), default=str))


@dataclass(frozen=True)
class HeavyList:
    """One list in a reply that can grow large, and how to cut it.

    Attributes
    ----------
    model : `str`
        The class name of the model that holds the list, such as
        ``"Target"``. The classes are private, so they are named, not
        imported. A generic model is named without its parameter (``"Page"``).
    fields : `tuple` [`str`, ...]
        The list fields, cut together to the same length. Several fields
        are parallel lists of one series (a light curve's times and fluxes).
        A field may also hold an astropy table (a `QTable` or `TimeSeries`):
        its rows are cut the same way, and the columns, units and metadata
        stay, so a cut table still says what it holds. A field may hold a
        specutils spectrum too: it is cut to its first samples, and never
        below one, because a spectrum cannot be empty.
    keep : `int`
        How many items the first cut keeps. Each later cut halves it. 0
        drops the list at once: a part of a spectrum or light curve would
        mislead.
    what : `str`
        What the items are, for the note, such as ``"frames"``.
    how_to_ask : `str`
        How a client asks for what was left out, for the note.
    """

    model: str
    fields: tuple[str, ...]
    keep: int
    what: str
    how_to_ask: str


_WEATHER_NOTE = "The first readings of the night are shown."
_PAGE_NOTE = "Ask for the rest with offset= (and a smaller limit=), or narrow the query's filters."

HEAVY_LISTS: tuple[HeavyList, ...] = (
    HeavyList(
        "Target",
        ("frames",),
        20,
        "frames",
        "List a target's frames with target_frames_query (night=, filter=, since=, until=, limit=).",
    ),
    HeavyList("Page", ("items",), 50, "items", _PAGE_NOTE),
    HeavyList("StellarObject", ("light_curve",), 0, "light curve points", "Read one star with star_get."),
    HeavyList("StellarSpectrum", ("data",), 0, "spectrum points", "Read one star with star_get."),
    HeavyList("StellarSpectrum", ("features",), 50, "spectral lines", "Read one star with star_get."),
    HeavyList("ObservationSchedule", ("weather",), 20, "weather readings", _WEATHER_NOTE),
    HeavyList("LiveGuidingStatus", ("history",), 50, "guiding samples", "The newest samples are first."),
    HeavyList(
        "Alignment",
        ("time_series",),
        0,
        "tracking points",
        "The jitter and drift of each alignment are worked out from all of them.",
    ),
    HeavyList(
        "TrackingRiskMap", ("scores",), 0, "rows of the sky map", "The app's Planetarium draws the map."
    ),
    HeavyList("FrameStatusReport", ("frames",), 50, "frames", "Ask about fewer frames."),
)
"""The heavy lists of the replies, by model. ``test_reply_shaper.py`` checks
that each model is one a public method returns and each field is a list."""

_HEAVY_BY_MODEL: dict[str, tuple[HeavyList, ...]] = {
    name: tuple(entry for entry in HEAVY_LISTS if entry.model == name)
    for name in {e.model for e in HEAVY_LISTS}
}


@dataclass(frozen=True)
class ShapedReply:
    """A reply cut to fit, and the notes that say what was cut.

    Attributes
    ----------
    reply : `Any`
        The reply, or a smaller copy.
    notes : `tuple` [`str`, ...]
        One note per heavy list that was cut. Empty when nothing was cut.
    """

    reply: Any
    notes: tuple[str, ...] = ()


def _model_name(model: BaseModel) -> str:
    """Name a model's class, without the parameter of a generic one.

    Parameters
    ----------
    model : `BaseModel`
        The model.

    Returns
    -------
    name : `str`
        For example ``"Page"`` for a ``Page[FrameRecord]``.
    """
    origin = type(model).__pydantic_generic_metadata__.get("origin")
    return (origin or type(model)).__name__


def _is_spectrum(value: Any) -> bool:
    """Say whether a value is a specutils spectrum.

    specutils is slow to import (issue #246), so the value is recognized by
    what it holds, not by its class.

    Parameters
    ----------
    value : `Any`
        Any value.

    Returns
    -------
    is_spectrum : `bool`
        `True` for an object with a spectral axis and a flux.
    """
    return hasattr(value, "spectral_axis") and hasattr(value, "flux")


def _cut_heavy_lists(value: Any, halvings: int, cut: dict[HeavyList, list[int]]) -> Any:
    """Copy a reply with each heavy list cut, recursively.

    Parameters
    ----------
    value : `Any`
        The reply, or a part of it.
    halvings : `int`
        How many times each list's ``keep`` is halved.
    cut : `dict` [`HeavyList`, `list` [`int`]]
        Filled with, per table entry, the items left out and the items
        there were, summed over every model cut.

    Returns
    -------
    value : `Any`
        The same value when nothing in it was cut, else a copy.
    """
    if isinstance(value, BaseModel):
        heavy = {
            field_name: entry
            for entry in _HEAVY_BY_MODEL.get(_model_name(value), ())
            for field_name in entry.fields
        }
        updates: dict[str, Any] = {}
        counted: set[HeavyList] = set()
        for field_name in type(value).model_fields:
            # A part the record has not loaded yet (a star's light curve and
            # spectra load on first use) is not in the reply either, so it is
            # not loaded here.
            if field_name not in value.__dict__:
                continue
            item = value.__dict__[field_name]
            entry = heavy.get(field_name)
            if entry is not None and (isinstance(item, list | tuple | Table) or _is_spectrum(item)):
                is_spectrum = _is_spectrum(item)
                # A spectrum cannot be empty, so it keeps at least one sample.
                keep = max(entry.keep >> halvings, 1 if is_spectrum else 0)
                length = len(item.flux) if is_spectrum else len(item)
                if length > keep:
                    if entry not in counted:
                        totals = cut.setdefault(entry, [0, 0])
                        totals[0] += length - keep
                        totals[1] += length
                        counted.add(entry)
                    item = item[:keep]
                    updates[field_name] = item
            smaller = _cut_heavy_lists(item, halvings, cut)
            if smaller is not item:
                updates[field_name] = smaller
        return value.model_copy(update=updates) if updates else value
    if isinstance(value, list | tuple):
        items = [_cut_heavy_lists(item, halvings, cut) for item in value]
        if all(new is old for new, old in zip(items, value, strict=True)):
            return value
        return type(value)(items) if isinstance(value, tuple) else items
    if isinstance(value, dict):
        changed = {key: _cut_heavy_lists(item, halvings, cut) for key, item in value.items()}
        return value if all(changed[key] is value[key] for key in value) else changed
    return value


def _cut_notes(cut: dict[HeavyList, list[int]], limit: int) -> tuple[str, ...]:
    """Write one note for each heavy list that was cut.

    Parameters
    ----------
    cut : `dict` [`HeavyList`, `list` [`int`]]
        Per table entry, the items left out and the items there were.
    limit : `int`
        The budget, for the note.

    Returns
    -------
    notes : `tuple` [`str`, ...]
        The notes, in table order.
    """
    return tuple(
        f"Left out {cut[entry][0]:,} of {cut[entry][1]:,} {entry.what} ({entry.model}.{entry.fields[0]}) "
        f"to fit the reply budget of {limit:,} characters. {entry.how_to_ask}"
        for entry in HEAVY_LISTS
        if entry in cut
    )


def shape_reply(reply: Any, budget: int | None = None) -> ShapedReply:
    """Shrink any tool reply to fit the MCP reply budget.

    When the reply is too long, every heavy list in it (`HEAVY_LISTS`, at any
    depth) is cut to its ``keep``, then to half of
    that, and so on, until the reply fits or every list is empty.

    Parameters
    ----------
    reply : `Any`
        What a tool returned.
    budget : `int`, optional
        The most characters the reply's JSON may have. `reply_budget` when
        omitted.

    Returns
    -------
    shaped : `ShapedReply`
        The reply (the same object when it fits) and a note per heavy list
        that was cut.
    """
    limit = reply_budget() if budget is None else budget
    if reply_characters(reply) <= limit:
        return ShapedReply(reply)
    largest_keep = max(entry.keep for entry in HEAVY_LISTS)
    halvings = 0
    while True:
        cut: dict[HeavyList, list[int]] = {}
        smaller = _cut_heavy_lists(reply, halvings, cut)
        notes = _cut_notes(cut, limit)
        fits = reply_characters(smaller) + sum(len(note) for note in notes) <= limit
        if cut and (fits or largest_keep >> halvings == 0):
            return ShapedReply(smaller, notes)
        if largest_keep >> halvings == 0:
            return ShapedReply(reply)
        halvings += 1
