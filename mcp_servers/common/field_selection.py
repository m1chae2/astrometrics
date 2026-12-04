"""Purpose: Let an AI client pick which parts of each returned record it reads.

Description: A query such as ``target_query`` returns whole records, and a
large one (a target with thousands of identified stars) fills the reply
budget with a few records. A tool that offers field selection also takes
``fields``, a list of dotted paths such as
``["id", "stacking.processed_image"]``.
Each item in the reply then holds only those paths, laid out the way the
record is (``{"id": ..., "stacking": {"processed_image": ...}}``).

A path may name a field of a pydantic record, a key of a mapping or an
entry of a list. A plain Python property is read only when its dotted path
is in the server's explicit list (`FieldSelection.readable_properties`),
because a property can do slow or large work. Each listed property has a
serializer that turns its value into plain JSON. Star lists inside such a
value are paged with ``list_limit`` and ``list_offset``, and are cut again,
with a note, when the whole reply would pass the reply budget.

This is an MCP-only option: the library's own query is unchanged.
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from astrometricslib.exceptions import InvalidArgumentError
from mcp_servers.common.reply_budget import reply_budget, serialize_reply

DEFAULT_LIST_LIMIT = 200
"""How many items of each nested list a reply holds when the client gives no
``list_limit``."""

MAXIMUM_LIST_LIMIT = 1000
"""The most items of each nested list a client may ask for."""

SELECTION_PARAMETERS = ("fields", "list_limit", "list_offset")
"""The arguments this module adds to a tool. The library method never sees
them."""


class ListWindow:
    """The slice of each nested list a reply holds, and what was cut.

    Parameters
    ----------
    offset : `int`
        How many items to skip at the start of each list.
    limit : `int`
        The most items to keep from each list.

    Attributes
    ----------
    offset : `int`
        How many items are skipped.
    limit : `int`
        The most items kept.
    cut_lists : `list` [`tuple` [`str`, `int`, `int`]]
        For each list that did not show every item: its label, how many
        items it shows and how many it has.
    """

    def __init__(self, offset: int, limit: int) -> None:
        """Set the slice; no list has been cut yet."""
        self.offset = offset
        self.limit = limit
        self.cut_lists: list[tuple[str, int, int]] = []

    def take(self, label: str, items: list[Any]) -> tuple[list[Any], int | None]:
        """Cut one list to the window.

        Parameters
        ----------
        label : `str`
            Names the list in the reply's note.
        items : `list`
            The whole list.

        Returns
        -------
        kept : `list`
            The items inside the window.
        next_offset : `int` or `None`
            The ``list_offset`` that reads the items after these, or `None`
            when none remain.
        """
        end = min(len(items), self.offset + self.limit)
        kept = items[self.offset : end]
        if end < len(items):
            self.cut_lists.append((label, len(kept), len(items)))
            return kept, end
        return kept, None


PropertySerializer = Callable[[Any, ListWindow], Any]
"""Turns the value of a readable property into plain JSON, paging its lists
through the `ListWindow`."""


@dataclass(frozen=True)
class FieldSelection:
    """What a tool offers when a client selects fields.

    Attributes
    ----------
    readable_properties : `Mapping` [`str`, `PropertySerializer`]
        Dotted path of each plain property a client may read, from the
        record's root, and the function that serializes its value.
    """

    readable_properties: Mapping[str, PropertySerializer] = field(default_factory=dict)

    def describe(self) -> str:
        """Describe the readable properties for the tool's description.

        Returns
        -------
        text : `str`
            A sentence that lists the paths, or an empty string.
        """
        if not self.readable_properties:
            return ""
        return " Readable properties: " + ", ".join(sorted(self.readable_properties)) + "."


def selection_schema_properties(selection: FieldSelection) -> dict[str, dict[str, Any]]:
    """Give the schema entries of the three selection arguments.

    Parameters
    ----------
    selection : `FieldSelection`
        What the tool offers.

    Returns
    -------
    properties : `dict` [`str`, `dict`]
        The JSON schema of ``fields``, ``list_limit`` and ``list_offset``.
    """
    return {
        "fields": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Dotted paths to read from each record, such as ['id', 'stacking.processed_image']. "
                "Each item in the reply holds only these paths, laid out like the record; 'id' is "
                "always included. Fields of the record are readable. A plain property is readable "
                "only if listed here." + selection.describe() + " Leave out to get whole records."
            ),
        },
        "list_limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAXIMUM_LIST_LIMIT,
            "description": (
                "With fields: the most items of each nested list (the field_stars of an astrometry stack) "
                f"to read. This tool uses {DEFAULT_LIST_LIMIT} when it is left out and allows at "
                f"most {MAXIMUM_LIST_LIMIT}."
            ),
        },
        "list_offset": {
            "type": "integer",
            "minimum": 0,
            "description": (
                "With fields: how many items to skip at the start of each nested list. Use the "
                "next_offset the reply gives. Defaults to 0."
            ),
        },
    }


def pop_selection_arguments(tool_name: str, kwargs: dict[str, Any]) -> tuple[list[str] | None, ListWindow]:
    """Remove the selection arguments from a call and check them.

    Parameters
    ----------
    tool_name : `str`
        The tool, for messages.
    kwargs : `dict` [`str`, `Any`]
        The client's arguments; the three selection arguments are removed.

    Returns
    -------
    fields : `list` [`str`] or `None`
        The requested paths with ``id`` first, or `None` when not selecting.
    window : `ListWindow`
        The slice of each nested list to read.

    Raises
    ------
    InvalidArgumentError
        If ``fields`` is not a list of text, a list argument is out of range,
        or a list argument is sent without ``fields``.
    """
    fields = kwargs.pop("fields", None)
    limit = kwargs.pop("list_limit", None)
    offset = kwargs.pop("list_offset", None)
    if fields is None:
        if limit is not None or offset is not None:
            raise InvalidArgumentError(
                f"{tool_name}: list_limit and list_offset apply only together with fields.",
                details={"tool": tool_name},
            )
        return None, ListWindow(0, DEFAULT_LIST_LIMIT)
    if not isinstance(fields, list) or not all(isinstance(path, str) and path for path in fields):
        raise InvalidArgumentError(
            f"{tool_name}: fields must be a list of dotted paths such as ['id', 'stacking.processed_image'].",
            details={"tool": tool_name},
        )
    limit = DEFAULT_LIST_LIMIT if limit is None else limit
    offset = 0 if offset is None else offset
    if not 1 <= limit <= MAXIMUM_LIST_LIMIT or offset < 0:
        raise InvalidArgumentError(
            f"{tool_name}: list_limit must be 1 to {MAXIMUM_LIST_LIMIT} and list_offset 0 or more; "
            f"got {limit} and {offset}.",
            details={"tool": tool_name, "list_limit": limit, "list_offset": offset},
        )
    paths = ["id", *(path for path in dict.fromkeys(fields) if path != "id")]
    return paths, ListWindow(offset, limit)


def _read_path(record: Any, path: str, selection: FieldSelection) -> tuple[Any, PropertySerializer | None]:
    """Read one dotted path from a record.

    Parameters
    ----------
    record : `Any`
        The record, usually a pydantic model.
    path : `str`
        The dotted path.
    selection : `FieldSelection`
        Names the properties that may be read.

    Returns
    -------
    value : `Any`
        What the path holds.
    serializer : `PropertySerializer` or `None`
        The serializer of a readable property, else `None`.

    Raises
    ------
    InvalidArgumentError
        If a segment is neither a field, a key, an index nor a readable
        property.
    """
    readable = selection.readable_properties
    current = record
    parts = path.split(".")
    for depth, part in enumerate(parts):
        prefix = ".".join(parts[: depth + 1])
        if isinstance(current, BaseModel) and part in type(current).model_fields:
            current = getattr(current, part)
        elif isinstance(current, Mapping) and part in current:
            current = current[part]
        elif isinstance(current, list | tuple) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        elif any(name == prefix or name.startswith(prefix + ".") for name in readable):
            try:
                current = getattr(current, part)
            except AttributeError as error:
                raise InvalidArgumentError(
                    f"The record has no readable '{prefix}'.", details={"path": path}
                ) from error
        else:
            allowed = ", ".join(sorted(readable)) or "none"
            raise InvalidArgumentError(
                f"fields: '{path}' is not a field of the record, and '{prefix}' is not a readable "
                f"property. The readable properties are: {allowed}.",
                details={"path": path, "readable_properties": sorted(readable)},
            )
    return current, readable.get(path)


def _set_nested(destination: dict[str, Any], path: str, value: Any) -> None:
    """Store a value at a dotted path, creating the inner dicts.

    Parameters
    ----------
    destination : `dict` [`str`, `Any`]
        The item being built.
    path : `str`
        The dotted path.
    value : `Any`
        The serialized value.
    """
    *parents, last = path.split(".")
    for part in parents:
        child = destination.get(part)
        if not isinstance(child, dict):
            child = destination[part] = {}
        destination = child
    destination[last] = value


def select_record(
    record: Any, paths: list[str], selection: FieldSelection, window: ListWindow
) -> dict[str, Any]:
    """Build the item for one record from the requested paths.

    Parameters
    ----------
    record : `Any`
        The record.
    paths : `list` [`str`]
        The dotted paths, ``id`` included.
    selection : `FieldSelection`
        Names the readable properties.
    window : `ListWindow`
        The slice of each nested list.

    Returns
    -------
    item : `dict` [`str`, `Any`]
        The selected values, laid out like the record.
    """
    item: dict[str, Any] = {}
    for path in paths:
        value, serializer = _read_path(record, path, selection)
        _set_nested(item, path, serializer(value, window) if serializer else serialize_reply(value))
    return item


def _build(result: Any, paths: list[str], selection: FieldSelection, window: ListWindow) -> Any:
    """Select the paths from a page, a list or one record.

    Parameters
    ----------
    result : `Any`
        What the library method returned.
    paths : `list` [`str`]
        The dotted paths.
    selection : `FieldSelection`
        Names the readable properties.
    window : `ListWindow`
        The slice of each nested list.

    Returns
    -------
    reply : `Any`
        For a `Page`: its ``items`` selected, with ``total`` and
        ``next_offset``. For a list: the selected items. Otherwise one item.
    """
    if isinstance(result, BaseModel) and hasattr(result, "items") and hasattr(result, "total"):
        return {
            "items": [select_record(record, paths, selection, window) for record in result.items],
            "total": result.total,
            "next_offset": result.next_offset,
        }
    if isinstance(result, list | tuple):
        return [select_record(record, paths, selection, window) for record in result]
    return select_record(result, paths, selection, window)


def select_fields(
    result: Any, paths: list[str], selection: FieldSelection, window: ListWindow, budget: int | None = None
) -> Any:
    """Select the paths of a result and fit the reply to the budget.

    Parameters
    ----------
    result : `Any`
        What the library method returned.
    paths : `list` [`str`]
        The dotted paths, ``id`` included.
    selection : `FieldSelection`
        Names the readable properties.
    window : `ListWindow`
        The slice of each nested list the client asked for.
    budget : `int`, optional
        The most characters the reply's JSON may have. `reply_budget` when
        omitted.

    Returns
    -------
    reply : `Any`
        The selected reply. When a nested list is cut, either at the
        client's ``list_limit`` or to fit the budget, the reply (a list becomes
        ``{"items": [...]}``) gains the key ``list_paging``: the lists cut,
        the ``list_offset`` that reads the rest and a sentence that says how
        to page.
    """
    limit = reply_budget() if budget is None else budget
    requested = window.limit
    while True:
        shown_window = ListWindow(window.offset, requested)
        reply = _build(result, paths, selection, shown_window)
        text_length = len(json.dumps(reply, separators=(",", ":"), default=str))
        if text_length <= limit or requested <= 1 or not _has_lists(reply):
            break
        requested = max(1, requested // 2)
    if not shown_window.cut_lists:
        return reply
    reason = (
        f"to fit the reply budget of {limit:,} characters"
        if requested < window.limit
        else f"at list_limit={requested}"
    )
    lists = [
        {"list": label, "shown": shown, "total": total} for label, shown, total in shown_window.cut_lists
    ]
    next_offset = window.offset + requested
    note = (
        f"Cut {len(lists)} nested list(s) {reason}: "
        + "; ".join(f"{entry['list']} shows {entry['shown']} of {entry['total']}" for entry in lists[:5])
        + (" ..." if len(lists) > 5 else "")
        + f". Read the next items with list_offset={next_offset} (list_limit up to {MAXIMUM_LIST_LIMIT}), "
        "or select one record with a narrower query."
    )
    paging = {"cut_lists": lists, "next_list_offset": next_offset, "note": note}
    if isinstance(reply, dict):
        return {**reply, "list_paging": paging}
    return {"items": reply, "list_paging": paging}


def _has_lists(reply: Any) -> bool:
    """Tell whether a reply holds a ``field_stars`` list that could shrink.

    Parameters
    ----------
    reply : `Any`
        The built reply.

    Returns
    -------
    has_lists : `bool`
        True when some dict in the reply has a non-empty ``field_stars`` list.
    """
    if isinstance(reply, dict):
        stars = reply.get("field_stars")
        if isinstance(stars, list) and stars:
            return True
        return any(_has_lists(value) for value in reply.values())
    if isinstance(reply, list):
        return any(_has_lists(value) for value in reply)
    return False


def _plain_number(value: Any) -> Any:
    """Turn a NumPy or Astropy scalar into a plain Python value.

    Parameters
    ----------
    value : `Any`
        The value.

    Returns
    -------
    plain : `Any`
        ``value.item()`` when it has one, else the value.
    """
    return value.item() if callable(getattr(value, "item", None)) else value


def serialize_astrometry_stacks(stacks: Mapping[str, Any], window: ListWindow) -> dict[str, Any]:
    """Serialize ``results.astrometry.stacks`` for a reply.

    Parameters
    ----------
    stacks : `Mapping` [`str`, `Any`]
        By stack configuration key (such as ``"ZWO ASI 533MM Pro@405mm"``),
        what astrometry found on the stack: ``stack_path``, ``wcs`` (an
        Astropy WCS) and ``field_stars`` (matched stars with ``name``, ``x``,
        ``y`` and ``star_id``).
    window : `ListWindow`
        The slice of each ``field_stars`` list to give.

    Returns
    -------
    serialized : `dict` [`str`, `dict`]
        By configuration key: ``stack_path``, ``wcs`` (the header cards of
        ``wcs.to_header()``), ``field_stars`` (the stars in the window),
        ``total_field_stars`` and, when stars remain after the window,
        ``next_offset``.
    """
    serialized: dict[str, Any] = {}
    for key, entry in stacks.items():
        wcs = getattr(entry, "wcs", None)
        header = wcs.to_header() if wcs is not None else {}
        cards = {
            name: _plain_number(value)
            for name, value in header.items()
            if name and not isinstance(value, list)
        }
        every_star = list(getattr(entry, "field_stars", None) or [])
        kept, next_offset = window.take(f"{key}.field_stars", every_star)
        field_stars = [
            {
                "name": getattr(star, "name", None),
                "x": _plain_number(getattr(star, "x", None)),
                "y": _plain_number(getattr(star, "y", None)),
                "star_id": _plain_number(getattr(star, "star_id", None)),
            }
            for star in kept
        ]
        converted: dict[str, Any] = {
            "stack_path": getattr(entry, "stack_path", None),
            "wcs": cards,
            "field_stars": field_stars,
            "total_field_stars": len(every_star),
        }
        if next_offset is not None:
            converted["next_offset"] = next_offset
        serialized[key] = converted
    return serialized
